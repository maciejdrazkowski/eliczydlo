"""Wspólne narzędzia ekranów: pobieranie plików, wgrywanie z limitem,
limit treści żądania, makra szablonów (tabela, potwierdzenie).

MUTACJA-DOWOD: (1) w `pobieranie.odpowiedz_plikiem` warunek
`is_relative_to(k.resolve)` zamieniony na `True` → czerwony
`test_pobieranie_odmawia_pliku_spoza_korzeni`; (2) w `limity.LimitTresci`
`odebrano > limit` zamienione na `False` i pominięty `Content-Length` →
czerwone `test_limit_tresci_*` oraz `test_prawdziwa_aplikacja_odrzuca_zbyt_duze_zadanie`;
(3) `sprawdz_potwierdzenie` zwracające bez porównania → czerwony
`test_potwierdzenie_wymaga_dokladnej_frazy`. Po cofnięciu zielono.
"""

from __future__ import annotations

import glob
import re
import tomllib
from pathlib import Path

import pytest
from fastapi import FastAPI, File, HTTPException, Request, UploadFile
from fastapi.testclient import TestClient

from eliczydlo.web import ekrany
from eliczydlo.web.limity import NARZUT_MULTIPART, LimitTresci
from eliczydlo.web.pobieranie import dozwolone_korzenie, odpowiedz_plikiem
from eliczydlo.web.strony import SZABLONY
from eliczydlo.web.wgrywanie import bezpieczna_nazwa, wczytaj_plik

# --- pobieranie ---------------------------------------------------------------


def _app_pobierania(plik, korzenie, nazwa=None):
    app = FastAPI()

    @app.get("/p")
    def p():
        return odpowiedz_plikiem(plik, korzenie=korzenie, nazwa=nazwa)

    return TestClient(app)


def test_pobieranie_oddaje_zalacznik_z_naglowkami(tmp_path):
    (tmp_path / "eksport").mkdir()
    plik = tmp_path / "eksport" / "kpir-2026.csv"
    plik.write_bytes("lp;opis\n1;zażółć\n".encode())
    odp = _app_pobierania(plik, [tmp_path / "eksport"]).get("/p")
    assert odp.status_code == 200
    assert odp.content == plik.read_bytes()
    assert odp.headers["content-type"].startswith("text/csv")
    assert odp.headers["content-disposition"].startswith("attachment;")
    assert "kpir-2026.csv" in odp.headers["content-disposition"]


def test_pobieranie_nazwa_z_polskimi_znakami_idzie_jako_filename_gwiazdka(tmp_path):
    plik = tmp_path / "a.pdf"
    plik.write_bytes(b"%PDF-1.4")
    odp = _app_pobierania(plik, [tmp_path], nazwa="Faktura zażółć.pdf").get("/p")
    assert odp.status_code == 200
    assert "filename*=utf-8''Faktura%20za%C5%BC%C3%B3%C5%82%C4%87.pdf" in odp.headers["content-disposition"]
    assert odp.headers["content-type"] == "application/pdf"


def test_pobieranie_odmawia_pliku_spoza_korzeni(tmp_path):
    korzen = tmp_path / "eksport"
    korzen.mkdir()
    poza = tmp_path / "sekret.csv"
    poza.write_bytes(b"x")
    assert _app_pobierania(poza, [korzen]).get("/p").status_code == 403
    # `..` rozwiązuje się poza korzeń.
    assert _app_pobierania(korzen / ".." / "sekret.csv", [korzen]).get("/p").status_code == 403


def test_pobieranie_odmawia_brakujacego_pliku_nieznanego_typu_i_zlej_nazwy(tmp_path):
    (tmp_path / "x.exe").write_bytes(b"MZ")
    (tmp_path / "ok.csv").write_bytes(b"a")
    assert _app_pobierania(tmp_path / "nie-ma.csv", [tmp_path]).get("/p").status_code == 404
    assert _app_pobierania(tmp_path, [tmp_path]).get("/p").status_code == 404  # katalog
    assert _app_pobierania(tmp_path / "x.exe", [tmp_path]).get("/p").status_code == 415
    assert _app_pobierania(tmp_path / "ok.csv", [tmp_path], nazwa="../ok.csv").get("/p").status_code == 400


def test_dozwolone_korzenie_to_eksport_i_biezace(ustawienia):
    korzenie = dozwolone_korzenie(ustawienia.cfg)
    assert korzenie == (ustawienia.cfg.sciezka("eksport"), ustawienia.cfg.sciezka("biezace"))


# --- wgrywanie i limit treści -------------------------------------------------

LIMIT_PLIKU = 100 * 1024
DOMYSLNY = 16 * 1024


def _app_wgrywania(wywolania: list[str]):
    app = FastAPI()

    @app.post("/formularz")
    async def formularz(request: Request) -> dict[str, int]:
        await request.body()
        wywolania.append("formularz")
        return {"ok": 1}

    @app.post("/plik")
    async def plik(plik: UploadFile = File(...)) -> dict[str, object]:
        wywolania.append("plik")
        nazwa, tresc = await wczytaj_plik(plik, limit=LIMIT_PLIKU, rozszerzenia={".mt940", ".sta"})
        return {"nazwa": nazwa, "rozmiar": len(tresc)}

    app.add_middleware(LimitTresci, domyslny=DOMYSLNY, limity_plikow={"/plik": LIMIT_PLIKU})
    return TestClient(app)


def _plik(rozmiar: int, nazwa: str = "wyciag.mt940"):
    return {"plik": (nazwa, b"x" * rozmiar, "application/octet-stream")}


def test_limit_tresci_domyslny_odcina_za_duzy_formularz_przed_trasa():
    wywolania: list[str] = []
    klient = _app_wgrywania(wywolania)
    assert klient.post("/formularz", content=b"a" * DOMYSLNY).status_code == 200
    odp = klient.post("/formularz", content=b"a" * (DOMYSLNY + 1))
    assert odp.status_code == 413
    assert wywolania == ["formularz"]


def test_limit_tresci_bez_content_length_liczy_strumien():
    wywolania: list[str] = []
    klient = _app_wgrywania(wywolania)

    def porcje():
        for _ in range(8):
            yield b"a" * (DOMYSLNY // 2)

    odp = klient.post("/formularz", content=porcje())
    assert odp.status_code == 413
    assert wywolania == []


def test_wgrywanie_plik_dokladnie_na_limicie_przechodzi_a_o_bajt_wiekszy_nie():
    wywolania: list[str] = []
    klient = _app_wgrywania(wywolania)
    ok = klient.post("/plik", files=_plik(LIMIT_PLIKU))
    assert ok.status_code == 200 and ok.json() == {"nazwa": "wyciag.mt940", "rozmiar": LIMIT_PLIKU}
    # Mieści się w limicie żądania (narzut multipart), ale ponad limit pliku:
    # odmawia druga warstwa (`wczytaj_plik`).
    za_duzy = klient.post("/plik", files=_plik(LIMIT_PLIKU + 1))
    assert za_duzy.status_code == 413
    assert wywolania == ["plik", "plik"]


def test_wgrywanie_plik_ponad_limit_zadania_odcina_middleware():
    wywolania: list[str] = []
    klient = _app_wgrywania(wywolania)
    odp = klient.post("/plik", files=_plik(LIMIT_PLIKU + NARZUT_MULTIPART + 1024))
    assert odp.status_code == 413
    assert wywolania == []


def test_wgrywanie_odmawia_rozszerzenia_pustego_pliku_i_czyści_nazwe():
    klient = _app_wgrywania([])
    assert klient.post("/plik", files=_plik(10, "wyciag.exe")).status_code == 415
    assert klient.post("/plik", files=_plik(0)).status_code == 400
    ok = klient.post("/plik", files=_plik(10, "..\\..\\sciezka/WYCIAG.MT940"))
    assert ok.status_code == 200 and ok.json()["nazwa"] == "WYCIAG.MT940"


def test_bezpieczna_nazwa():
    assert bezpieczna_nazwa("a/b/c.sta") == "c.sta"
    assert bezpieczna_nazwa("x\x00y.csv") == "xy.csv"
    assert len(bezpieczna_nazwa("a" * 500 + ".csv")) == 120
    for zla in (None, "", "..", "/", "\x00"):
        with pytest.raises(HTTPException):
            bezpieczna_nazwa(zla)


def test_prawdziwa_aplikacja_odrzuca_zbyt_duze_zadanie(klient):
    odp = klient.post("/logowanie", content=b"a" * (ekrany.LIMIT_FORMULARZA + 1))
    assert odp.status_code == 413
    assert "default-src 'self'" in odp.headers["content-security-policy"]  # nagłówki bezpieczeństwa też na 413
    assert klient.get("/logowanie").status_code == 200


# --- makra szablonów ----------------------------------------------------------


def _makra():
    return SZABLONY.env.get_template("wspolne/makra.html").make_module({"csrf": "token-csrf-sesji"})


def test_potwierdzenie_nieodwracalne_renderuje_fraze_token_i_csrf():
    html = str(
        _makra().potwierdzenie_nieodwracalne(
            "/zamknij", "token-operacji-0123456789", "Zamknięcie miesiąca", ["Zablokuje wpisy.", "Nie da się cofnąć."],
            "ZAMKNIJ 2026-09", "Zamknij miesiąc", [("miesiac", "2026-09")],
        )
    )
    assert re.search(r'action="/zamknij(?:\?[^"]*)?"', html)
    assert "<code>ZAMKNIJ 2026-09</code>" in html
    assert 'name="csrf" value="token-csrf-sesji"' in html
    assert 'name="token_operacji" value="token-operacji-0123456789"' in html
    assert 'name="miesiac" value="2026-09"' in html
    assert 'name="potwierdzenie" required' in html
    assert "<li>Zablokuje wpisy.</li>" in html


def test_potwierdzenie_wymaga_dokladnej_frazy():
    ekrany.sprawdz_potwierdzenie("ZAMKNIJ 2026-09", "ZAMKNIJ 2026-09")
    ekrany.sprawdz_potwierdzenie("  ZAMKNIJ 2026-09 ", "ZAMKNIJ 2026-09")
    for zle in ("", "zamknij 2026-09", "ZAMKNIJ 2026-10", "ZAMKNIJ"):
        with pytest.raises(HTTPException) as blad:
            ekrany.sprawdz_potwierdzenie(zle, "ZAMKNIJ 2026-09")
        assert blad.value.status_code == 400


def test_makro_tabeli_renderuje_wiersze_etykiety_kolumn_i_pusty_stan():
    makra = _makra()
    kolumny = [ekrany.Kolumna("numer", "Numer"), ekrany.Kolumna("brutto", "Brutto", liczba=True)]
    html = str(makra.tabela(kolumny, [{"numer": "FV/1<b>", "brutto": "12,30 zł"}]))
    assert 'data-label="Numer"' in html and 'class="liczba"' in html
    assert "12,30 zł" in html
    assert "FV/1&lt;b&gt;" in html  # autoescape
    assert "Brak faktur." in str(makra.tabela(kolumny, [], "Brak faktur."))


def test_makro_wgrywania_ma_multipart_i_akceptowane_rozszerzenia():
    html = str(_makra().formularz_wgrywania("/bank/mt940", "token-operacji-0123456789", "plik", ".mt940,.sta", "1 MiB", "Wgraj"))
    assert 'enctype="multipart/form-data"' in html
    assert 'accept=".mt940,.sta"' in html and "do 1 MiB" in html


# --- pakowanie ----------------------------------------------------------------


def test_pakiet_zawiera_wszystkie_szablony_i_pliki_statyczne():
    """Wzorce `package-data` w `pyproject.toml` obejmują KAŻDY plik szablonu
    i pliku statycznego strony, także w podkatalogach ekranów (instalacja z
    koła nie ma checkoutu; brak pliku w kole = strona bez szablonu).
    `static/README.md` jest celowo poza kołem. Semantyka `**` stdlib jest
    tą samą, której używa setuptools.

    Bez filtra po rozszerzeniu: wcześniej test patrzył tylko na
    `.html/.js/.css`, więc `static/ikony.svg` przeszedł bramkę, a
    serwer zainstalowany z koła oddawał 500 na każdej stronie."""
    src = Path(__file__).resolve().parents[2]
    pakiet = src / "eliczydlo"
    wzorce = tomllib.loads((src / "pyproject.toml").read_text(encoding="utf-8"))["tool"]["setuptools"][
        "package-data"
    ]["eliczydlo"]
    pokryte = {
        Path(p).relative_to(pakiet).as_posix()
        for wzorzec in wzorce
        if wzorzec.startswith("web/")
        for p in glob.glob(str(pakiet / wzorzec), recursive=True)
    }
    web = pakiet / "web"
    na_dysku = {
        p.relative_to(pakiet).as_posix()
        for katalog in (web / "szablony", web / "static")
        for p in katalog.rglob("*")
        if p.is_file() and p != web / "static" / "README.md"
    }
    assert na_dysku <= pokryte, sorted(na_dysku - pokryte)
    assert "web/szablony/wspolne/makra.html" in pokryte
