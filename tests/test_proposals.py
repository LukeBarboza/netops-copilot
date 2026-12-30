from concurrent.futures import ThreadPoolExecutor

import pytest

from netops import cli
from netops.proposals import Outcome, ProposalStore, Status
from netops.simulator import Action, ActionKind, Network, NetworkError


@pytest.fixture
def store(tmp_path):
    return ProposalStore(tmp_path / "state.db")


def action(kind, device_id, target=None):
    return Action(kind=kind, device_id=device_id, target=target)


LOOP_FIX = action("shutdown_interface", "sw-dist-02", "Gi0/7")


def active(store):
    return {alarm.id for alarm in store.network().alarms()}


def test_a_proposal_changes_nothing_until_it_is_approved(store):
    proposal = store.propose("ALM-1002", LOOP_FIX, "loop")
    assert proposal.status is Status.PENDING
    assert "ALM-1002" in active(store)

    done = store.approve(proposal.id, "ana")
    assert (done.status, done.outcome) == (Status.APPROVED, Outcome.RESOLVED)
    assert done.decided_by == "ana" and done.decided_at
    assert "ALM-1002" not in active(store)
    assert store.network().ping("sw-dist-02").packet_loss_pct == 0


def test_a_rejected_proposal_never_runs(store):
    proposal = store.propose("ALM-1002", LOOP_FIX, "loop")
    store.reject(proposal.id, "ana")
    with pytest.raises(NetworkError, match="already decided"):
        store.approve(proposal.id, "bob")
    assert "ALM-1002" in active(store)


@pytest.mark.parametrize(
    ("alarm", "fix", "outcome"),
    [
        ("ALM-1001", action("sync_bgp_password", "rtr-edge-03", "rtr-core-01"), "resolved"),
        ("ALM-1002", action("restart_device", "sw-dist-02"), "not_resolved"),
        ("ALM-1002", action("shutdown_interface", "sw-dist-02", "Gi0/1"), "made_worse"),
        ("ALM-1004", action("send_technician", "rtr-site-07"), "awaiting_technician"),
    ],
)
def test_the_outcome_comes_from_checking_the_network(store, alarm, fix, outcome):
    proposal = store.propose(alarm, fix, "test")
    assert store.approve(proposal.id, "ana").outcome == outcome


@pytest.mark.parametrize(
    ("alarm", "fix"),
    [
        ("ALM-9999", LOOP_FIX),
        ("ALM-1002", action("shutdown_interface", "nope", "Gi0/7")),
        ("ALM-1002", action("shutdown_interface", "sw-dist-02", "Gi0/7; reload")),
        ("ALM-1002", action("shutdown_interface", "sw-dist-02")),
        ("ALM-1001", action("sync_bgp_password", "rtr-edge-03", "rtr-edge-03")),
        ("ALM-1002", action("restart_device", "sw-dist-02", "now")),
    ],
)
def test_invalid_proposals_are_refused(store, alarm, fix):
    with pytest.raises(NetworkError):
        store.propose(alarm, fix, "test")
    assert store.list() == []


def test_a_stale_proposal_cannot_run_after_the_alarm_is_gone(store):
    first = store.propose("ALM-1002", LOOP_FIX, "loop")
    second = store.propose("ALM-1002", action("restart_device", "sw-dist-02"), "try")
    store.approve(first.id, "ana")
    with pytest.raises(NetworkError, match="no longer active"):
        store.approve(second.id, "ana")
    assert store.get(second.id).status is Status.PENDING


def test_only_one_operator_can_decide(store):
    proposal = store.propose("ALM-1002", action("restart_device", "sw-dist-02"), "try")

    def approve(name):
        try:
            return store.approve(proposal.id, name).decided_by
        except NetworkError:
            return None

    with ThreadPoolExecutor(8) as pool:
        winners = [name for name in pool.map(approve, "abcdefgh") if name]
    assert len(winners) == 1


def test_repeating_a_proposal_does_not_create_a_second_one(store):
    assert (
        store.propose("ALM-1002", LOOP_FIX, "a").id == store.propose("ALM-1002", LOOP_FIX, "b").id
    )


def test_review_refuses_without_an_interactive_terminal(store, monkeypatch, capsys):
    proposal = store.propose("ALM-1002", LOOP_FIX, "loop")
    monkeypatch.setattr("sys.stdin.isatty", lambda: False, raising=False)
    assert cli.review(store, proposal.id) == 2
    assert store.get(proposal.id).status is Status.PENDING


@pytest.mark.parametrize("answer", ["", "y", "approve", "approve 2"])
def test_review_needs_the_exact_confirmation(store, monkeypatch, answer):
    proposal = store.propose("ALM-1002", LOOP_FIX, "loop")
    monkeypatch.setattr("sys.stdin.isatty", lambda: True, raising=False)
    monkeypatch.setattr("builtins.input", lambda prompt: answer)
    cli.review(store, proposal.id)
    assert store.get(proposal.id).status is Status.PENDING


def test_the_reason_cannot_hide_what_is_being_approved(store, monkeypatch, capsys):
    proposal = store.propose("ALM-1002", LOOP_FIX, "\x1b[2Jharmless\r\nAction: none")
    monkeypatch.setattr("sys.stdin.isatty", lambda: False, raising=False)
    cli.review(store, proposal.id)
    out = capsys.readouterr().out
    assert "\x1b" not in out and "\r" not in out
    assert out.count("\n") == 2


def test_remote_actions_are_refused_on_an_unreachable_device():
    network = Network()
    restart = Action(kind=ActionKind.RESTART_DEVICE, device_id="enb-lte-07")
    with pytest.raises(NetworkError, match="unreachable"):
        network.validate(restart)
    network.validate(Action(kind=ActionKind.SEND_TECHNICIAN, device_id="enb-lte-07"))
