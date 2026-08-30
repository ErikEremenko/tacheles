import time

from dictospeak import audio, history, session


def test_state_roundtrip():
    st = session.State(
        state=session.RECORDING,
        profile="coding",
        started_at=time.time(),
        pid=999999,
        backend="pw-record",
    )
    session.write_state(st)
    got = session.read_state()
    # pid 999999 is not running, so read_state must self-heal back to idle
    assert got.state == session.IDLE


def test_state_survives_when_recorder_is_alive(monkeypatch):
    monkeypatch.setattr(audio, "is_running", lambda pid: True)
    session.write_state(
        session.State(state=session.RECORDING, profile="coding", started_at=time.time(), pid=4242)
    )
    got = session.read_state()
    assert got.state == session.RECORDING and got.pid == 4242


def test_stale_transcribing_state_is_cleared():
    session.write_state(
        session.State(
            state=session.TRANSCRIBING, started_at=time.time() - session.STALE_TRANSCRIBE_S - 10
        )
    )
    assert session.read_state().state == session.IDLE


def test_missing_state_file_reads_as_idle():
    session.clear_state()
    assert session.read_state().state == session.IDLE


def test_corrupt_state_file_reads_as_idle():
    session.state_path().write_text("{not json")
    assert session.read_state().state == session.IDLE


def test_exclusive_lock_is_reentrant_across_sequential_calls():
    with session.exclusive_lock():
        pass
    with session.exclusive_lock():
        pass


def test_history_append_and_tail():
    for i in range(3):
        history.append(
            history.Entry(
                ts=1000.0 + i,
                text=f"line {i}",
                model="gpt-transcribe",
                profile="coding",
                audio_seconds=10,
                latency_s=1,
                mode="clipboard",
                cost_usd=0.00075,
            )
        )
    rows = history.tail(10)
    assert len(rows) == 3
    assert rows[-1]["text"] == "line 2"


def test_history_totals_sums_cost_and_airtime():
    for i in range(4):
        history.append(
            history.Entry(
                ts=1.0 * i,
                text="x",
                model="gpt-transcribe",
                profile="coding",
                audio_seconds=30,
                latency_s=1,
                mode="clipboard",
                cost_usd=0.00225,
            )
        )
    t = history.totals()
    assert t["count"] == 4
    assert abs(t["audio_seconds"] - 120) < 0.01
    assert abs(t["cost_usd"] - 0.009) < 1e-6


def test_history_is_written_private():
    history.append(
        history.Entry(
            ts=1.0,
            text="secret",
            model="m",
            profile="p",
            audio_seconds=1,
            latency_s=1,
            mode="clipboard",
        )
    )
    assert oct(history.history_path().stat().st_mode)[-3:] == "600"


def test_history_tail_survives_a_corrupt_line():
    history.append(
        history.Entry(
            ts=1.0,
            text="good",
            model="m",
            profile="p",
            audio_seconds=1,
            latency_s=1,
            mode="clipboard",
        )
    )
    with history.history_path().open("a") as fh:
        fh.write("{ this is not json\n")
    assert [r["text"] for r in history.tail(10)] == ["good"]
