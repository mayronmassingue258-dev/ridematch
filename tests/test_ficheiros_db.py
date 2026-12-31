"""Alojamento sem disco permanente (Vercel): os ficheiros enviados ficam também na base de dados e voltam a
aparecer depois de um reinício (disco /tmp limpo)."""
import os


def test_ficheiro_sobrevive_a_disco_limpo(client, monkeypatch):
    m = client.app_module
    monkeypatch.setattr(m, "FILE_STORE", "db")
    path = os.path.join(m.DOCUMENTS_FOLDER, "teste_vercel.pdf")
    with m.app.test_request_context():
        m.store_file(path, b"%PDF-1.4 conteudo de teste")
        os.remove(path)                                   # "reinício": o disco temporário perdeu o ficheiro
        assert m.ensure_local_file(path)
        with open(path, "rb") as f:
            assert f.read() == b"%PDF-1.4 conteudo de teste"
        m.remove_stored_file(path)
        assert not os.path.exists(path) and not m.ensure_local_file(path)
        assert not m.ensure_local_file(os.path.join(m.DOCUMENTS_FOLDER, "nunca_existiu.pdf"))


def test_disco_normal_nao_usa_a_base(client):
    m = client.app_module
    assert m.FILE_STORE == "disk"
    with m.app.test_request_context():
        assert not m.ensure_local_file(os.path.join(m.DOCUMENTS_FOLDER, "nao_existe.pdf"))
