from carescout.guardrails import LoopDetector


def test_loop_detector_warns_then_aborts():
    d = LoopDetector()
    verdicts = [d.check("u", "click", {"ref": 3}) for _ in range(5)]
    assert verdicts == ["ok", "ok", "warn", "warn", "abort"]


def test_different_page_or_input_is_not_a_loop():
    d = LoopDetector()
    assert d.check("a", "click", {"ref": 1}) == "ok"
    assert d.check("b", "click", {"ref": 1}) == "ok"
    assert d.check("a", "click", {"ref": 2}) == "ok"
    assert d.check("a", "click", {"ref": 1}) == "ok"
