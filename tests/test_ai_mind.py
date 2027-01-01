from backend.ai_mind import classify_task, mind_directive


def test_mind_classifies_software_work():
    assert classify_task("Fix my Python code and add tests") == "engineering"


def test_mind_classifies_research():
    assert classify_task("Research the latest API changes and cite sources") == "research"


def test_mind_directive_includes_bounded_execution_and_truthfulness():
    directive = mind_directive("Build a React website", "nuvio-coder")
    assert "bounded loop" in directive
    assert "Never invent successful test" in directive
    assert "ENGINEERING ROUTE" in directive
