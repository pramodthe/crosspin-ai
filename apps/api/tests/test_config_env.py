import os

from config import load_env_file


def test_env_file_fills_missing_variables_only(tmp_path, monkeypatch):
    env = tmp_path / ".env"
    env.write_text(
        "# comment\n"
        "\n"
        "DRC_TEST_A=one\n"
        'export DRC_TEST_B="two words"\n'
        "DRC_TEST_C=from-file\n"
        "not a setting\n"
    )
    monkeypatch.setenv("DRC_TEST_C", "from-environment")
    monkeypatch.delenv("DRC_TEST_A", raising=False)
    monkeypatch.delenv("DRC_TEST_B", raising=False)
    loaded = load_env_file(env)
    assert loaded == ["DRC_TEST_A", "DRC_TEST_B"]
    assert os.environ["DRC_TEST_A"] == "one"
    assert os.environ["DRC_TEST_B"] == "two words"
    assert os.environ["DRC_TEST_C"] == "from-environment"
    monkeypatch.delenv("DRC_TEST_A")
    monkeypatch.delenv("DRC_TEST_B")


def test_missing_env_file_sets_nothing(tmp_path):
    assert load_env_file(tmp_path / "absent.env") == []
