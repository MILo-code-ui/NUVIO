import pytest
from backend import coding_team

def test_accepts_source_files():
    files = coding_team.validate_repository_files({'backend/example.py': 'print(1)'})
    assert files['backend/example.py'] == 'print(1)'

@pytest.mark.parametrize('path', ['../secrets.py', '/etc/passwd.py', 'backend/.env', '.github/workflows/deploy.yml', 'backend/api_token.py', 'backend/requirements.lock'])
def test_rejects_unsafe_paths(path):
    with pytest.raises(ValueError):
        coding_team.validate_repository_files({path: 'not allowed'})

def test_limits_file_count():
    files = {f'backend/file_{i}.py': 'x' for i in range(coding_team.MAX_FILES + 1)}
    with pytest.raises(ValueError):
        coding_team.validate_repository_files(files)

def test_extracts_fenced_json():
    assert coding_team._extract_json('```json\n{"approved": true}\n```') == {'approved': True}

def test_status_does_not_disclose_keys(monkeypatch):
    monkeypatch.setenv('NUVIO_CODING_TEAM_ENABLED', 'true')
    monkeypatch.setenv('NUVIO_CODING_CLAUDE_API_KEY', 'claude-secret')
    monkeypatch.setenv('NUVIO_CODING_GPT_API_KEY', 'gpt-secret')
    monkeypatch.setenv('NUVIO_CODING_CLAUDE_MODEL', 'claude-model')
    monkeypatch.setenv('NUVIO_CODING_GPT_MODEL', 'gpt-model')
    status = coding_team.coding_team_status()
    assert status['ready'] is True
    assert 'claude-secret' not in repr(status)
    assert 'gpt-secret' not in repr(status)

def test_run_cooldown(monkeypatch):
    coding_team._last_run_by_user.clear()
    clock = {'now': 1000.0}
    monkeypatch.setattr(coding_team.time, 'monotonic', lambda: clock['now'])
    assert coding_team.reserve_user_run('user-1') is True
    assert coding_team.reserve_user_run('user-1') is False
    clock['now'] += 3601
    assert coding_team.reserve_user_run('user-1') is True
    coding_team._last_run_by_user.clear()

def test_rejects_secret_like_source_content():
    with pytest.raises(ValueError, match="credential"):
        coding_team.validate_repository_files({
            "backend/settings.py": 'API_KEY = "sk-ant-abcdefghijklmnopqrstuvwxyz123456"'
        })

def test_github_fetch_requires_token(monkeypatch):
    import asyncio
    monkeypatch.delenv("NUVIO_CODING_GITHUB_TOKEN", raising=False)
    with pytest.raises(RuntimeError, match="GitHub read-only access"):
        asyncio.run(coding_team.fetch_github_source_files(["backend/main.py"]))


def test_github_repository_path_rejects_traversal():
    with pytest.raises(ValueError):
        coding_team.validate_repository_files({"../backend/main.py": "source"})
