"""Alarm ingestion: a feed publishes alarms to Kafka and a worker investigates each one.

Delivery is at least once. The offset is committed only after the result is stored, and a
repeated alarm is recognised and skipped.
"""

import asyncio
import logging
from collections.abc import Awaitable, Callable

import anthropic
from aiokafka import AIOKafkaConsumer, AIOKafkaProducer
from mcp import Client
from pydantic import ValidationError

from netops.agent import DEFAULT_MODEL, AgentError, Investigation, investigate
from netops.investigations import InvestigationStore
from netops.proposals import ProposalStore
from netops.recorded import replay
from netops.retrieval import KnowledgeBase
from netops.server import build_server
from netops.simulator import DEFAULT_WORLD, Alarm

TOPIC = "network.alarms"
DEAD_LETTERS = "network.alarms.dead-letter"
GROUP = "netops-agent"
# An investigation takes well under a minute. Past this, Kafka gives the alarm to another worker.
MAX_INVESTIGATION_MS = 600_000

log = logging.getLogger("netops.pipeline")

OnToolCall = Callable[[str, dict], None]
Agent = Callable[[Alarm, OnToolCall], Awaitable[Investigation]]


async def feed(servers: str, interval: float) -> None:
    producer = AIOKafkaProducer(bootstrap_servers=servers, acks="all", enable_idempotence=True)
    async with producer:
        for alarm in DEFAULT_WORLD.alarms:
            # Same device, same partition: alarms of one device stay in order.
            await producer.send_and_wait(
                TOPIC, alarm.model_dump_json().encode(), key=alarm.device_id.encode()
            )
            log.info("published %s", alarm.id)
            await asyncio.sleep(interval)


async def handle(value: bytes, store: InvestigationStore, agent: Agent, name: str) -> bool:
    """Investigate one message. False means that it is not a valid alarm."""
    try:
        alarm = Alarm.model_validate_json(value)
    except ValidationError:
        return False
    if not store.start(alarm, name):
        log.info("%s was already handled", alarm.id)
        return True
    log.info("%s received", alarm.id)
    try:
        result = await agent(alarm, lambda tool, args: store.add_step(alarm.id, tool, args))
    except AgentError as error:
        store.fail(alarm.id, str(error))
        log.warning("%s failed: %s", alarm.id, error)
    else:
        store.finish(alarm.id, result)
        log.info("%s diagnosed: %s", alarm.id, result.diagnosis.root_cause)
    return True


def recorded_agent(proposals: ProposalStore, knowledge: KnowledgeBase) -> Agent:
    async def run(alarm: Alarm, on_tool_call: OnToolCall) -> Investigation:
        async with Client(build_server(proposals, knowledge)) as mcp:
            try:
                return await replay(alarm.id, mcp, on_tool_call=on_tool_call)
            except AgentError as error:
                failure = error  # The MCP session would wrap it in an ExceptionGroup.
        raise failure

    return run


def api_agent(
    proposals: ProposalStore, knowledge: KnowledgeBase, claude: anthropic.AsyncAnthropic, model: str
) -> Agent:
    async def run(alarm: Alarm, on_tool_call: OnToolCall) -> Investigation:
        async with Client(build_server(proposals, knowledge)) as mcp:
            try:
                return await investigate(
                    alarm.id, claude, mcp, model=model, on_tool_call=on_tool_call
                )
            except (AgentError, anthropic.AnthropicError) as error:
                failure = error
        if isinstance(failure, anthropic.AnthropicError):
            raise AgentError(f"Claude API: {type(failure).__name__}") from failure
        raise failure

    return run


async def work(servers: str, proposals: ProposalStore, name: str, model: str = DEFAULT_MODEL):
    store = InvestigationStore(proposals.path)
    knowledge = KnowledgeBase()
    await asyncio.to_thread(knowledge.search, "warm up")
    if name == "api":
        agent = api_agent(proposals, knowledge, anthropic.AsyncAnthropic(), model)
    else:
        agent = recorded_agent(proposals, knowledge)

    consumer = AIOKafkaConsumer(
        TOPIC,
        bootstrap_servers=servers,
        group_id=GROUP,
        enable_auto_commit=False,
        auto_offset_reset="earliest",
        max_poll_interval_ms=MAX_INVESTIGATION_MS,
    )
    producer = AIOKafkaProducer(bootstrap_servers=servers, acks="all")
    async with consumer, producer:
        log.info("waiting for alarms, agent: %s", name)
        # getone, not batches: a commit then covers only alarms that were really handled.
        while True:
            message = await consumer.getone()
            if not await handle(message.value or b"", store, agent, name):
                log.warning("not an alarm, moved to %s", DEAD_LETTERS)
                await producer.send_and_wait(DEAD_LETTERS, message.value, key=message.key or b"-")
            await consumer.commit()
