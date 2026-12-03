"""Ekran „Rozliczenie roczne” na stronie: lista kontrolna, zamknięcie
roku i wgrywanie załącznika rocznego (zastępuje `QFileDialog`,
`rozliczenie_roczne.py:723`).

Wgrywanie: limit 10 MiB po stronie aplikacji (`EKRAN.limity_wgrywania`),
rozszerzenia i sygnatury zawartości, oczyszczona nazwa (bez katalogów, `..` i
znaków sterujących), brak nadpisania cudzego pliku, sprzątanie po duplikacie.
Skutek sprawdzany w bazie (`dokument`), w dzienniku zdarzeń i na dysku.
Plik `deploy/caddy/eliczydlo.caddy` ma osobny `handle` z 12 MiB dla tej trasy.

MUTACJA-DOWOD: w `polecenia.zarejestruj_zalacznik_roczny_z_bajtow`
usunięcie sprawdzenia `zawartosc.startswith(sygnatury)` → czerwony
`test_zlosliwe_pliki_sa_odrzucane_i_nic_nie_zostaje`; w
`wgrywanie.bezpieczna_nazwa` zastąpienie `.name` pełną ścieżką → czerwony
`test_nazwa_z_katalogami_laduje_w_katalogu_zalacznikow`; usunięcie wpisu
`limity_wgrywania` z `EKRAN` → czerwony
`test_za_duzy_plik_dostaje_413_przed_rozebraniem_formularza`. Po cofnięciu zielono.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from eliczydlo.klienci import polecenia
from eliczydlo.klienci import sesja as sesja_bazy
from eliczydlo.web import ekrany
from eliczydlo.web.ekrany import LIMIT_ZALACZNIK_ROCZNY
from tests.conftest import zasiej_zbieg_tytulow
from tests.web.dane_ekranow import ROK, liczba, rok_gotowy_do_zamkniecia, wpis_kosztowy
from tests.web.mapa_pokrycia import pokrywa_mutacje
from tests.web.pomocnicze import zaloguj


@pytest.fixture(autouse=True)
def _zbieg_tytulow(baza_ksiegowa):
    """Zaliczka i składka liczą się tylko przy zbiegu tytułów (kod 05 10)."""
    zasiej_zbieg_tytulow(baza_ksiegowa)


TOKEN = "token-rozliczenia-0123456789abcdef"


class _PoKoncuRoku(date):
    """`date.today` po zakończeniu roku 2026 i jego roku składkowego: brama „rok jeszcze trwa” w
    `uslugi.podatki.dane_rozliczenia_rocznego` jest otwarta."""

    @classmethod
    def today(cls) -> "_PoKoncuRoku":
        return cls(2027, 3, 1)


@pytest.fixture
def po_koncu_roku(monkeypatch):
    monkeypatch.setattr(polecenia, "date", _PoKoncuRoku)

PDF = b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\ntrailer\n<<>>\n%%EOF\n"
RACINE = Path(__file__).resolve().parents[3]


def _dane(csrf: str, token: str = TOKEN) -> dict[str, str]:
    return {"csrf": csrf, "token_operacji": token, "rok": str(ROK)}


def _wgraj(klient, csrf, nazwa, zawartosc, token=TOKEN):
    return klient.post(
        "/rozliczenie-roczne/zalacznik",
        data=_dane(csrf, token),
        files={"plik": (nazwa, zawartosc, "application/octet-stream")},
    )


def _katalog(ustawienia) -> Path:
    return ustawienia.cfg.sciezka("biezace") / str(ROK) / "zalaczniki-roczne"


def _pliki(ustawienia) -> list[Path]:
    katalog = _katalog(ustawienia)
    return sorted(katalog.iterdir()) if katalog.is_dir() else []


def test_widok_zgadza_sie_z_adapterem(klient, konto, zegar, ustawienia, baza_ksiegowa):
    wpis_kosztowy(baza_ksiegowa, f"{ROK}-01")
    zaloguj(klient, zegar)
    odp = klient.get(f"/rozliczenie-roczne?rok={ROK}")
    assert odp.status_code == 200
    dane = polecenia.pobierz_dane_rozliczenia_rocznego(
        ustawienia.cfg, baza_ksiegowa, ROK, kontekst=sesja_bazy.nowy_kontekst("t", zrodlo="test", powod="t")
    )
    assert dane.pozycje
    for pozycja in dane.pozycje:
        assert pozycja.nazwa in odp.text
        assert pozycja.status in odp.text
    assert dane.brama
    assert "Przygotowanie rozliczenia jest wyłączone" in odp.text  # rok niegotowy: powód widoczny, przycisk wyłączony
    assert "Zamknij rok" not in odp.text


@pokrywa_mutacje("zamknij_rok")
def test_przygotowanie_rozliczenia_zamyka_rok_po_pisemnym_potwierdzeniu(
    klient, konto, zegar, ustawienia, baza_ksiegowa, po_koncu_roku
):
    rok_gotowy_do_zamkniecia(baza_ksiegowa)
    csrf = zaloguj(klient, zegar)
    strona = klient.get(f"/rozliczenie-roczne?rok={ROK}")
    assert f"ZAMKNIJ ROK {ROK}" in strona.text
    zle = klient.post("/rozliczenie-roczne/zamknij", data={**_dane(csrf), "potwierdzenie": "tak"})
    assert zle.status_code == 400
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM zamkniecie_roku") == 0
    przed = liczba(baza_ksiegowa, "SELECT count(*) FROM dziennik_zdarzen")
    odp = klient.post("/rozliczenie-roczne/zamknij", data={**_dane(csrf), "potwierdzenie": f"ZAMKNIJ ROK {ROK}"})
    assert odp.status_code == 200, odp.text
    wiersz = baza_ksiegowa.execute("SELECT suma_kontrolna FROM zamkniecie_roku WHERE rok = ?", (ROK,)).fetchone()
    assert wiersz is not None and wiersz[0] in odp.text
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM dziennik_zdarzen") > przed
    assert list(ustawienia.cfg.sciezka("eksport").glob("*")), "eksport audytowy w dane/eksport"


@pokrywa_mutacje("zarejestruj_zalacznik_roczny_z_bajtow")
def test_zalacznik_laduje_na_dysku_w_rejestrze_i_w_dzienniku(klient, konto, zegar, ustawienia, baza_ksiegowa):
    csrf = zaloguj(klient, zegar)
    przed = liczba(baza_ksiegowa, "SELECT count(*) FROM dziennik_zdarzen")
    odp = _wgraj(klient, csrf, "zestawienie 2026.pdf", PDF)
    assert odp.status_code == 200, odp.text
    assert "wszedł do rejestru dokumentów" in odp.text
    pliki = _pliki(ustawienia)
    assert len(pliki) == 1 and pliki[0].name.endswith("-zestawienie 2026.pdf")
    assert pliki[0].read_bytes() == PDF  # bajt w bajt, nic nie zmieniono w drodze
    wiersz = baza_ksiegowa.execute("SELECT sciezka, rodzaj, zrodlo FROM dokument").fetchone()
    assert wiersz is not None and Path(wiersz[0]) == pliki[0] and wiersz[1] == "inny"
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM dziennik_zdarzen") > przed


def test_zalacznik_jeden_wiersz_a_ta_sama_tresc_pod_nowym_tokenem_to_duplikat(
    klient, konto, zegar, ustawienia, baza_ksiegowa
):
    csrf = zaloguj(klient, zegar)
    pierwszy = _wgraj(klient, csrf, "a.pdf", PDF)
    drugi = _wgraj(klient, csrf, "a.pdf", PDF)
    assert pierwszy.status_code == drugi.status_code == 200
    assert "nie została wykonana drugi raz" in drugi.text
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM dokument") == 1
    trzeci = _wgraj(klient, csrf, "inna-nazwa.pdf", PDF, token=TOKEN + "x")
    assert trzeci.status_code == 200 and "już jest w rejestrze" in trzeci.text
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM dokument") == 1
    assert len(_pliki(ustawienia)) == 1  # plik z odrzuconego duplikatu nie został na dysku


def test_nazwa_z_katalogami_laduje_w_katalogu_zalacznikow(klient, konto, zegar, ustawienia, baza_ksiegowa, tmp_path):
    csrf = zaloguj(klient, zegar)
    for numer, nazwa in enumerate(("../../../evil.pdf", "..\\..\\evil2.pdf", "/etc/passwd.pdf", "a/b/c.pdf")):
        odp = _wgraj(klient, csrf, nazwa, PDF + bytes([numer]), token=TOKEN + str(numer))
        assert odp.status_code == 200, (nazwa, odp.text)
    nazwy = [p.name for p in _pliki(ustawienia)]
    assert len(nazwy) == 4
    assert all("/" not in n and "\\" not in n and ".." not in n.replace("-", "") for n in nazwy)
    assert {n.split("-", 1)[1] for n in nazwy} == {"evil.pdf", "evil2.pdf", "passwd.pdf", "c.pdf"}
    # Nic nie powstało poza katalogiem załączników roku.
    for plik in tmp_path.rglob("evil*.pdf"):
        assert plik.parent == _katalog(ustawienia)
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM dokument") == 4


@pytest.mark.parametrize(
    ("nazwa", "zawartosc", "kod"),
    [
        ("program.exe", b"MZ\x90\x00", 415),
        ("strona.html", b"<html><script>alert(1)</script>", 415),
        ("obraz.svg", b"<svg onload=alert(1)>", 415),
        ("skrypt.pdf.exe", PDF, 415),
        ("bez-rozszerzenia", PDF, 415),
        ("pusty.pdf", b"", 400),
        ("udaje.pdf", b"<html><script>alert(1)</script>", 409),
        ("udaje.png", PDF, 409),
        ("udaje.xlsx", b"MZ\x90\x00 to nie zip", 409),
        ("binarny.csv", b"a;b\n1;2\x00\x00\n", 409),
        ("binarny.txt", b"tekst\x00ukryty", 409),
    ],
)
def test_zlosliwe_pliki_sa_odrzucane_i_nic_nie_zostaje(klient, konto, zegar, ustawienia, baza_ksiegowa, nazwa, zawartosc, kod):
    csrf = zaloguj(klient, zegar)
    odp = _wgraj(klient, csrf, nazwa, zawartosc)
    assert odp.status_code == kod, odp.text
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM dokument") == 0
    assert _pliki(ustawienia) == []


def test_nazwa_ze_znakami_sterujacymi_jest_oczyszczona(klient, konto, zegar, ustawienia, baza_ksiegowa):
    """Klient httpx koduje znaki sterujące w nazwie procentowo, więc surowy multipart składamy ręcznie."""
    csrf = zaloguj(klient, zegar)
    granica = "granica-testowa-xyz"
    pola = b"".join(
        f'--{granica}\r\nContent-Disposition: form-data; name="{nazwa}"\r\n\r\n{wartosc}\r\n'.encode()
        for nazwa, wartosc in _dane(csrf).items()
    )
    plik = (
        f'--{granica}\r\nContent-Disposition: form-data; name="plik"; filename="ra'.encode()
        + b"\x00por\x1bt\x7f.pdf"
        + b'"\r\nContent-Type: application/pdf\r\n\r\n'
        + PDF
        + f"\r\n--{granica}--\r\n".encode()
    )
    odp = klient.post(
        "/rozliczenie-roczne/zalacznik",
        content=pola + plik,
        headers={"content-type": f"multipart/form-data; boundary={granica}"},
    )
    assert odp.status_code == 200, odp.text
    (zapisany,) = _pliki(ustawienia)
    assert zapisany.name.endswith("-raport.pdf")
    assert not any(ord(znak) < 32 or ord(znak) == 127 for znak in zapisany.name)


def test_za_duzy_plik_dostaje_413_przed_rozebraniem_formularza(klient, konto, zegar, ustawienia, baza_ksiegowa):
    csrf = zaloguj(klient, zegar)
    za_duzy = PDF + b"x" * LIMIT_ZALACZNIK_ROCZNY  # o bajty większy niż limit pliku
    odp = _wgraj(klient, csrf, "duzy.pdf", za_duzy)
    assert odp.status_code == 413
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM dokument") == 0
    assert _pliki(ustawienia) == []
    # Dokładnie na limicie plik przechodzi.
    na_limicie = PDF + b"x" * (LIMIT_ZALACZNIK_ROCZNY - len(PDF))
    assert len(na_limicie) == LIMIT_ZALACZNIK_ROCZNY
    ok = _wgraj(klient, csrf, "granica.pdf", na_limicie, token=TOKEN + "y")
    assert ok.status_code == 200, ok.text[:300]
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM dokument") == 1


def test_formularz_ma_limit_aplikacji_zadeklarowany_w_ekranie():
    zarejestrowany = {w.ekran.klucz: w.ekran for w in ekrany.zaladuj()}["rozliczenie_roczne"]
    assert zarejestrowany.limity_wgrywania == {"/rozliczenie-roczne/zalacznik": 10 * 1024 * 1024}


def test_caddy_ma_osobny_handle_z_limitem_12_mib_dla_zalacznika_przed_ogolnym():
    tekst = (RACINE / "deploy" / "caddy" / "eliczydlo.caddy").read_text(encoding="utf-8")
    aktywne = [linia.strip() for linia in tekst.splitlines() if linia.strip() and not linia.strip().startswith("#")]
    indeks = aktywne.index("handle /rozliczenie-roczne/zalacznik {")
    assert aktywne[indeks + 1 : indeks + 4] == ["request_body {", "max_size 12MiB", "}"]
    assert indeks < aktywne.index("handle {")  # pierwszy pasujący wygrywa: szczegółowy przed ogólnym


def test_wgrywanie_bez_csrf_jest_odrzucone(klient, konto, zegar, ustawienia, baza_ksiegowa):
    zaloguj(klient, zegar)
    odp = klient.post(
        "/rozliczenie-roczne/zalacznik",
        data={"token_operacji": TOKEN, "rok": str(ROK)},
        files={"plik": ("a.pdf", PDF, "application/pdf")},
    )
    assert odp.status_code in (400, 403)
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM dokument") == 0


@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_tor_spolki_nie_ma_tego_ekranu(klient, konto, zegar, ustawienia, forma_prawna):
    csrf = zaloguj(klient, zegar)
    assert klient.get(f"/rozliczenie-roczne?rok={ROK}").status_code == 404
    assert _wgraj(klient, csrf, "a.pdf", PDF).status_code == 404
