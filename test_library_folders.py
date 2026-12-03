import json
import pytest
from backend import portfolio as library


@pytest.mark.parametrize('kind', ['strategy', 'portfolio'])
def test_folder_rename_preserves_complete_saved_payload(tmp_path, monkeypatch, kind):
    root = tmp_path / kind
    source = root / 'Original'
    source.mkdir(parents=True)
    payload = {'strategy': {'id': 's1'}, 'folder': 'Original',
               'batch_name': 'Original', 'trades': [{'profit': i} for i in range(1500)]}
    if kind == 'portfolio':
        payload = {'meta': {'id':'p1', 'name':'Portfolio', 'folder':'Original'}, 'strategies':[payload]}
    path = source / 'record.json'
    path.write_text(json.dumps(payload), encoding='utf-8')
    original = path.read_bytes()
    library.rename_saved_folder(root, 'Original', 'Nueva')
    assert (root / 'Nueva' / 'record.json').read_bytes() == original
    assert not source.exists()
    monkeypatch.setattr(library, 'STRATEGY_DIR' if kind == 'strategy' else 'PORTFOLIO_DIR', root)
    records = (library.StrategyRecord if kind == 'strategy' else library.Portfolio).list_all()
    assert records[0]['folder'] == 'Nueva'
    if kind == 'strategy':
        assert records[0]['batch_name'] == 'Nueva'


def test_folder_rename_rejects_collision_and_traversal(tmp_path):
    (tmp_path / 'Original').mkdir()
    (tmp_path / 'Existing').mkdir()
    with pytest.raises(FileExistsError):
        library.rename_saved_folder(tmp_path, 'Original', 'Existing')
    for name in ('..', '../outside', 'C:\\outside', "quote'name", 'trailing.'):
        with pytest.raises(ValueError):
            library.rename_saved_folder(tmp_path, 'Original', name)
    assert (tmp_path / 'Original').exists()


def test_folder_api_uses_selected_library_and_reports_errors(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from backend import api
    for kind, attr in [('strategy', 'STRATEGY_DIR'), ('portfolio', 'PORTFOLIO_DIR')]:
        root = tmp_path / kind
        (root / 'Original').mkdir(parents=True)
        monkeypatch.setattr(api, attr, root)
    client = TestClient(api.app)
    for kind in ('strategy', 'portfolio'):
        assert client.patch(f'/api/library-folder/{kind}/Original', json={'name':'Nueva'}).status_code == 200
        assert client.patch(f'/api/library-folder/{kind}/Original', json={'name':'Otra'}).status_code == 404
        assert client.patch(f'/api/library-folder/{kind}/Nueva', json={'name':'..'}).status_code == 422
        assert (tmp_path / kind / 'Nueva').exists()
