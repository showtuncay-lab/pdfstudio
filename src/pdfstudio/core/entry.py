"""Alt islem giris noktasi: server (ve PyMuPDF) yalniz alt islemde yuklenir, arayuz islemi hizli acilir."""


def serve(req, res):
    from .server import serve as _serve
    _serve(req, res)
