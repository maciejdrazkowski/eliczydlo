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

from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.kpir import model as kpir_model
from eliczydlo.kpir import zamkniecie as kpir_zamkniecie
from eliczydlo.kpir import zamkniecie_roku
from eliczydlo.klienci import polecenia
from eliczydlo.klienci import sesja as sesja_bazy
from eliczydlo.podatki import rejestr_regul
from eliczydlo.uslugi import kpir as uslugi_kpir
from eliczydlo.web import ekrany
from eliczydlo.web.ekrany import LIMIT_ZALACZNIK_ROCZNY
from tests.stare_fikstury import kontekst_testowy, zasiej_zbieg_tytulow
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
    return {"csrf": csrf, "token_operacji": token, "rok": str(ROK), "data_dokumentu": f"{ROK}-03-15"}


def _wgraj(klient, csrf, nazwa, zawartosc, token=TOKEN):
    return klient.post(
        "/rozliczenie-roczne/zalacznik",
        data=_dane(csrf, token),
        files={"plik": (nazwa, zawartosc, "application/octet-stream")},
    )


def test_data_dokumentu_trafia_do_rejestru_i_wyznacza_rok_listy(klient, konto, zegar, ustawienia, baza_ksiegowa):
    csrf = zaloguj(klient, zegar)
    odp = _wgraj(klient, csrf, "zestawienie 2026.pdf", PDF)
    assert odp.status_code == 200, odp.text
    (data,) = baza_ksiegowa.execute("SELECT data_dokumentu FROM dokument").fetchone()
    assert data == f"{ROK}-03-15"


def test_data_spoza_roku_ekranu_jest_odrzucona_i_nic_nie_zostaje(klient, konto, zegar, ustawienia, baza_ksiegowa):
    """Załącznik z datą spoza roku ekranu nie trafiłby na jego listę, więc adapter odmawia przed zapisem."""
    csrf = zaloguj(klient, zegar)
    odp = klient.post(
        "/rozliczenie-roczne/zalacznik",
        data={**_dane(csrf), "data_dokumentu": f"{ROK - 1}-12-31"},
        files={"plik": ("zestawienie.pdf", PDF, "application/pdf")},
    )
    assert odp.status_code != 200
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM dokument") == 0
    assert _pliki(ustawienia) == []


def test_okno_lokalne_kopiuje_zalacznik_jak_strona(tmp_path, konto, ustawienia, baza_ksiegowa):
    """Okno wskazuje plik z dowolnego katalogu. Rejestr dostaje kopię w katalogu roku, więc skasowanie
    oryginału nic nie zabiera. Przed poprawką okno rejestrowało ścieżkę oryginału."""
    zrodlo = tmp_path / "Pobrane" / "zestawienie.pdf"
    zrodlo.parent.mkdir()
    zrodlo.write_bytes(PDF)
    polecenia.zarejestruj_zalacznik_roczny(
        ustawienia.cfg, baza_ksiegowa, str(zrodlo), ROK, f"{ROK}-03-15", kontekst=kontekst_testowy("okno")
    )
    zrodlo.unlink()
    pliki = _pliki(ustawienia)
    assert len(pliki) == 1 and pliki[0].read_bytes() == PDF
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM dokument") == 1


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


def _rok_bez_remanentu_koncowego(conn) -> None:
    """Rok jak `rok_gotowy_do_zamkniecia`, bez ostatniego kroku: remanentu końcowego jeszcze nie ma."""
    kpir_model.zapisz_remanent_poczatkowy(conn, rok=ROK, data_spisu=date(ROK, 1, 1), wartosc=Decimal("0"))
    wpis_kosztowy(conn, f"{ROK}-01")
    for numer in range(1, 13):
        kpir_zamkniecie.zamknij_miesiac(conn, f"{ROK}-{numer:02d}")


@pokrywa_mutacje("zamknij_rok")
def test_odmowa_zamkniecia_roku_zwalnia_token_a_poprawka_tym_samym_tokenem_zamyka_rok(
    klient, konto, zegar, ustawienia, baza_ksiegowa, po_koncu_roku
):
    _rok_bez_remanentu_koncowego(baza_ksiegowa)
    csrf = zaloguj(klient, zegar)
    dane = {**_dane(csrf, "token-zamkniecia-zwolnij-0123456789"), "potwierdzenie": f"ZAMKNIJ ROK {ROK}"}
    odmowa = klient.post("/rozliczenie-roczne/zamknij", data=dane)
    assert odmowa.status_code == 409, odmowa.text
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM zamkniecie_roku") == 0

    zamkniecie_roku.zapisz_remanent_koncowy(
        baza_ksiegowa, rok=ROK, data_spisu=date(ROK, 12, 31), wartosc=Decimal("0")
    )
    poprawka = klient.post("/rozliczenie-roczne/zamknij", data=dane)
    assert poprawka.status_code == 200, poprawka.text
    wiersz = baza_ksiegowa.execute("SELECT suma_kontrolna FROM zamkniecie_roku WHERE rok = ?", (ROK,)).fetchone()
    assert wiersz is not None and wiersz[0] in poprawka.text


def test_zamkniecie_roku_w_trakcie_roku_odmawia_i_nie_zapisuje(
    klient, konto, zegar, ustawienia, baza_ksiegowa, monkeypatch
):
    """R204#2: 22.12.2026 rok z remanentem końcowym na 31.12 i zamkniętymi miesiącami nie może się zamknąć przed
    swoim końcem. POST odmawia komunikatem „jeszcze trwa” i nie zostawia wiersza w `zamkniecie_roku`. Zegar ustawia test,
    bo fixture w conftest stawia go po końcu roku."""
    monkeypatch.setattr(uslugi_kpir, "_dzis", lambda: date(ROK, 12, 22))
    rok_gotowy_do_zamkniecia(baza_ksiegowa)
    csrf = zaloguj(klient, zegar)
    odp = klient.post("/rozliczenie-roczne/zamknij", data={**_dane(csrf), "potwierdzenie": f"ZAMKNIJ ROK {ROK}"})
    assert odp.status_code == 409, odp.text
    assert "jeszcze trwa" in odp.text
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM zamkniecie_roku") == 0


def test_gotowosc_roku_w_trakcie_roku_niesie_powod_jeszcze_trwa(ustawienia, baza_ksiegowa, monkeypatch):
    """R204#2: strona i okno biorą gotowość z `pobierz_gotowosc_roku`. W trakcie roku niesie ona powód „jeszcze trwa”
    i nie pozwala zamknąć roku, nawet gdy remanent i miesiące są gotowe."""
    monkeypatch.setattr(uslugi_kpir, "_dzis", lambda: date(ROK, 12, 22))
    rok_gotowy_do_zamkniecia(baza_ksiegowa)

    gotowosc = polecenia.pobierz_gotowosc_roku(
        ustawienia.cfg, baza_ksiegowa, ROK, kontekst=kontekst_testowy("gotowość roku w trakcie roku")
    )

    assert "jeszcze trwa" in gotowosc.powod_niegotowosci
    assert gotowosc.mozna_zamknac is False


@pokrywa_mutacje("zarejestruj_zalacznik_roczny_z_bajtow")
def test_zalacznik_laduje_na_dysku_w_rejestrze_i_w_dzienniku(klient, konto, zegar, ustawienia, baza_ksiegowa):
    csrf = zaloguj(klient, zegar)
    przed = liczba(baza_ksiegowa, "SELECT count(*) FROM dziennik_zdarzen")
    odp = _wgraj(klient, csrf, "zestawienie 2026.pdf", PDF)
    assert odp.status_code == 200, odp.text
    # Komunikat podaje datę dokumentu z formularza, bo to ona wyznacza rok listy załączników.
    assert f"wszedł do rejestru dokumentów z datą {ROK}-03-15" in odp.text
    pliki = _pliki(ustawienia)
    assert len(pliki) == 1 and pliki[0].name.endswith("-zestawienie 2026.pdf")
    assert pliki[0].read_bytes() == PDF  # bajt w bajt, nic nie zmieniono w drodze
    wiersz = baza_ksiegowa.execute("SELECT sciezka, rodzaj, zrodlo FROM dokument").fetchone()
    assert wiersz is not None and Path(wiersz[0]) == pliki[0] and wiersz[1] == "inny"
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM dziennik_zdarzen") > przed


@pytest.mark.parametrize(("data", "kod"), [("", 400), (f"{ROK - 1}-12-31", 409)])
def test_zalacznik_bez_daty_albo_z_innym_rokiem_to_odmowa_bez_zapisu(
    klient, konto, zegar, ustawienia, baza_ksiegowa, data, kod
):
    """Data dokumentu jest wymagana i musi być w roku panelu. Bez tego załącznik nie wracałby na listę roku,
    z której go dodano: pusta data to 400 z formularza, data z innego roku to odmowa usługi (409) bez zapisu."""
    csrf = zaloguj(klient, zegar)
    dane = _dane(csrf, TOKEN + "x")
    dane["data_dokumentu"] = data
    odp = klient.post(
        "/rozliczenie-roczne/zalacznik",
        data=dane,
        files={"plik": ("zestawienie.pdf", PDF, "application/octet-stream")},
    )
    assert odp.status_code == kod, odp.text
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM dokument") == 0
    assert _pliki(ustawienia) == []


def test_zalacznik_jeden_wiersz_a_ta_sama_tresc_pod_nowym_tokenem_to_duplikat(
    klient, konto, zegar, ustawienia, baza_ksiegowa
):
    csrf = zaloguj(klient, zegar)
    pierwszy = _wgraj(klient, csrf, "a.pdf", PDF)
    drugi = _wgraj(klient, csrf, "a.pdf", PDF)
    assert pierwszy.status_code == drugi.status_code == 200
    assert "nic nie zapisano drugi raz" in drugi.text
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM dokument") == 1
    trzeci = _wgraj(klient, csrf, "inna-nazwa.pdf", PDF, token=TOKEN + "x")
    # Duplikat to odmowa (409 z `blad`), a nie sukces z komunikatem.
    assert trzeci.status_code == 409 and "już jest w rejestrze" in trzeci.text
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM dokument") == 1
    assert len(_pliki(ustawienia)) == 1  # plik z odrzuconego duplikatu nie został na dysku


@pokrywa_mutacje("zarejestruj_zalacznik_roczny_z_bajtow")
def test_odmowa_zalacznika_zwalnia_token_a_poprawione_wyslanie_zapisuje_wiersz(
    klient, konto, zegar, ustawienia, baza_ksiegowa
):
    """Plik z obcą zawartością to odmowa przed zapisem bajtów: token się zwalnia i poprawiony plik tym samym
    tokenem trafia do rejestru. Bez zwolnienia ten sam token oddałby zapamiętaną odmowę jako niepewną."""
    csrf = zaloguj(klient, zegar)
    zly = _wgraj(klient, csrf, "udaje.pdf", b"<html><script>alert(1)</script>")
    assert zly.status_code == 409, zly.text
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM dokument") == 0
    assert _pliki(ustawienia) == []
    poprawny = _wgraj(klient, csrf, "zestawienie 2026.pdf", PDF)
    assert poprawny.status_code == 200, poprawny.text
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM dokument") == 1
    assert len(_pliki(ustawienia)) == 1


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


def test_wskazowka_strat_na_stronie_czyta_udzial_z_rejestru(klient, konto, zegar, ustawienia, baza_ksiegowa, monkeypatch):
    """Reguła podmieniona na 40% zmienia liczbę w wskazówce nad tabelą strat, a stara 50% znika."""
    nowe = tuple(
        replace(r, wartosc=Decimal("0.4")) if r.klucz == rejestr_regul.PIT_STRATA_UDZIAL_ROCZNY else r
        for r in rejestr_regul.REGULY
    )
    monkeypatch.setattr(rejestr_regul, "REGULY", nowe)
    zaloguj(klient, zegar)
    odp = klient.get(f"/rozliczenie-roczne?rok={ROK}")
    assert odp.status_code == 200
    assert "najwyżej 40% straty" in odp.text
    assert "najwyżej 50% straty" not in odp.text


# --- straty z lat ubiegłych (art. 9 ust. 3) ---


def _straty(klient, csrf: str, sciezka: str, token: str, **pola: str):
    """POST jednej operacji strat; każdy zapis dostaje własny token, bo ten sam token zwróciłby wynik poprzedniego."""
    dane = {"csrf": csrf, "token_operacji": token, "rok": str(ROK), **pola}
    return klient.post(f"/rozliczenie-roczne/straty/{sciezka}", data=dane)


def _wpis_przychodowy(conn, miesiac: str, kwota: int) -> None:
    """Jeden wpis KPiR z przychodem (dowód wewnętrzny): kol10 i kol11 to ta sama kwota."""
    lp = conn.execute("SELECT COALESCE(MAX(lp), 0) + 1 FROM kpir_wpis WHERE rok = ?", (ROK,)).fetchone()[0]
    conn.execute(
        """
        INSERT INTO kpir_wpis (
            rok, lp, miesiac, data_zdarzenia, kol4_nr_dowodu, kol6_nazwa, kol7_adres, kol8_opis,
            kol9_wartosc_sprzedanych_towarow, kol10_pozostale_przychody, kol11_razem_przychod,
            kol12_zakup_towarow, kol13_koszty_uboczne_zakupu, kol14_wynagrodzenia, kol15_pozostale_wydatki,
            kol16_razem_wydatki, kol17_wolna, kol18_koszty_br, kol19_uwagi, zrodlo_typ, miesiac_zamkniety
        ) VALUES (?, ?, ?, ?, 'RECZNY/2', 'Odbiorca', 'ul. Testowa 2', 'wpis przychodowy testowy',
                  0, ?, ?, 0, 0, 0, 0, 0, 0, 0, '', 'dowod_wewnetrzny', 0)
        """,
        (ROK, lp, miesiac, f"{miesiac}-15", kwota, kwota),
    )
    conn.commit()


def _rok_z_przychodem(conn, kwota: int) -> None:
    """Rok kompletny (oba remanenty, dwanaście miesięcy zamkniętych) z dochodem `kwota` zł."""
    kpir_model.zapisz_remanent_poczatkowy(conn, rok=ROK, data_spisu=date(ROK, 1, 1), wartosc=Decimal("0"))
    _wpis_przychodowy(conn, f"{ROK}-01", kwota)
    for numer in range(1, 13):
        kpir_zamkniecie.zamknij_miesiac(conn, f"{ROK}-{numer:02d}")
    zamkniecie_roku.zapisz_remanent_koncowy(conn, rok=ROK, data_spisu=date(ROK, 12, 31), wartosc=Decimal("0"))


@pokrywa_mutacje("dodaj_strate")
def test_dodanie_straty_z_zeznania_zapisuje_wiersz_i_dziennik(klient, konto, zegar, ustawienia, baza_ksiegowa):
    csrf = zaloguj(klient, zegar)
    przed = liczba(baza_ksiegowa, "SELECT count(*) FROM dziennik_zdarzen")
    odp = _straty(klient, csrf, "dodaj", "token-straty-dodaj-0123456789abcdef",
                  rok_powstania="2025", kwota="100000,00", odliczono_przed="0", jednorazowe_przed_programem="nie", uwagi="")
    assert odp.status_code == 200, odp.text
    assert "Zapisano stratę" in odp.text
    wiersz = baza_ksiegowa.execute("SELECT rok_powstania, kwota, pochodzenie FROM strata_z_lat").fetchone()
    assert tuple(wiersz) == (2025, "100000.00", "reczne")
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM dziennik_zdarzen") > przed


@pokrywa_mutacje("wylicz_strate_z_ksiag")
def test_wyliczenie_straty_z_ksiag_zapisuje_strate_z_dochodu_ujemnego(
    klient, konto, zegar, ustawienia, baza_ksiegowa
):
    rok_gotowy_do_zamkniecia(baza_ksiegowa)  # wpis kosztowy 100 zł: dochód roku −100 zł
    csrf = zaloguj(klient, zegar)
    odp = _straty(klient, csrf, "z-ksiag", "token-straty-zksiag-0123456789abcdef",
                  rok_powstania=str(ROK), odliczono_przed="0", jednorazowe_przed_programem="nie")
    assert odp.status_code == 200, odp.text
    wiersz = baza_ksiegowa.execute("SELECT rok_powstania, kwota, pochodzenie FROM strata_z_lat").fetchone()
    assert tuple(wiersz) == (ROK, "100.00", "ksiegi")


@pytest.mark.parametrize(("rok_drugi", "zapisow", "komunikat"), [
    ("2024", 2, "Zapisano stratę"),
    ("2025", 1, "nic nie zapisano drugi raz"),
])
def test_skrot_danych_straty_inne_dane_to_zapis_a_te_same_to_powtorka(
    klient, konto, zegar, baza_ksiegowa, rok_drugi, zapisow, komunikat
):
    # Inne dane to strata z innego roku: na jeden rok przypada jedna strata, więc sama inna kwota byłaby odmową.
    csrf = zaloguj(klient, zegar)
    token = "token-straty-skrot-0123456789abcdef"
    _straty(klient, csrf, "dodaj", token, rok_powstania="2025", kwota="100000,00", odliczono_przed="0",
            jednorazowe_przed_programem="nie", uwagi="")
    drugi = _straty(klient, csrf, "dodaj", token, rok_powstania=rok_drugi, kwota="100000,00", odliczono_przed="0",
                    jednorazowe_przed_programem="nie", uwagi="")
    assert komunikat in drugi.text, drugi.text
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM strata_z_lat") == zapisow


@pokrywa_mutacje("dodaj_strate")
def test_odmowa_straty_zwalnia_token_i_poprawiona_strata_sie_zapisuje(klient, konto, zegar, ustawienia, baza_ksiegowa):
    csrf = zaloguj(klient, zegar)
    token = "token-straty-zwolnij-dodaj-0123456789abcdef"
    zle = _straty(klient, csrf, "dodaj", token, rok_powstania="2025", kwota="100000,00", odliczono_przed="200000,00",
                  jednorazowe_przed_programem="nie", uwagi="")
    assert "Odliczono przed programem" in zle.text
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM strata_z_lat") == 0
    odp = _straty(klient, csrf, "dodaj", token, rok_powstania="2025", kwota="100000,00", odliczono_przed="0",
                  jednorazowe_przed_programem="nie", uwagi="")
    assert "Zapisano stratę" in odp.text, odp.text
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM strata_z_lat") == 1


@pokrywa_mutacje("wylicz_strate_z_ksiag")
def test_odmowa_wyliczenia_z_ksiag_zwalnia_token_i_poprawka_zapisuje_strate(
    klient, konto, zegar, ustawienia, baza_ksiegowa
):
    rok_gotowy_do_zamkniecia(baza_ksiegowa)  # wpis kosztowy 100 zł: dychód roku −100 zł
    csrf = zaloguj(klient, zegar)
    token = "token-straty-zwolnij-zksiag-0123456789abcdef"
    zle = _straty(klient, csrf, "z-ksiag", token, rok_powstania=str(ROK), odliczono_przed="500,00",
                  jednorazowe_przed_programem="nie")
    assert "Odliczono przed programem" in zle.text
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM strata_z_lat") == 0
    odp = _straty(klient, csrf, "z-ksiag", token, rok_powstania=str(ROK), odliczono_przed="0",
                  jednorazowe_przed_programem="nie")
    assert odp.status_code == 200, odp.text
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM strata_z_lat") == 1


@pokrywa_mutacje("odlicz_strate")
def test_odmowa_odliczenia_zwalnia_token_i_poprawione_odliczenie_sie_zapisuje(
    klient, konto, zegar, ustawienia, baza_ksiegowa
):
    csrf = zaloguj(klient, zegar)
    _straty(klient, csrf, "dodaj", "token-straty-zwolnij-odl-dodaj-0123456789abcdef", rok_powstania="2025",
            kwota="100000,00", odliczono_przed="0", jednorazowe_przed_programem="nie", uwagi="")
    strata_id = baza_ksiegowa.execute("SELECT id FROM strata_z_lat").fetchone()[0]
    _rok_z_przychodem(baza_ksiegowa, 80000)
    token = "token-straty-zwolnij-odl-0123456789abcdef"
    zle = _straty(klient, csrf, "odlicz", token, strata=str(strata_id), kwota="60000,00", jednorazowe="")
    assert "najwyżej 50000,00 zł" in zle.text
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM strata_odliczenie") == 0
    odp = _straty(klient, csrf, "odlicz", token, strata=str(strata_id), kwota="50000,00", jednorazowe="")
    assert "Zapisano odliczenie" in odp.text, odp.text
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM strata_odliczenie") == 1


@pokrywa_mutacje("usun_odliczenie_straty")
def test_odmowa_usuniecia_odliczenia_zwalnia_token_i_poprawka_usuwa(klient, konto, zegar, ustawienia, baza_ksiegowa):
    _rok_z_przychodem(baza_ksiegowa, 80000)
    csrf = zaloguj(klient, zegar)
    _straty(klient, csrf, "dodaj", "token-straty-zwolnij-usunod-dodaj-0123456789abcdef", rok_powstania="2025",
            kwota="100000,00", odliczono_przed="0", jednorazowe_przed_programem="nie", uwagi="")
    strata_id = baza_ksiegowa.execute("SELECT id FROM strata_z_lat").fetchone()[0]
    _straty(klient, csrf, "odlicz", "token-straty-zwolnij-usunod-odlicz-0123456789abcdef",
            strata=str(strata_id), kwota="50000,00", jednorazowe="")
    odliczenie_id = baza_ksiegowa.execute("SELECT id FROM strata_odliczenie").fetchone()[0]
    token = "token-straty-zwolnij-usunod-0123456789abcdef"
    # Nieistniejące odliczenie to odmowa domeny po potwierdzeniu, więc token ma się zwolnić.
    _straty(klient, csrf, "odliczenie-usun", token, odliczenie_id="99999", potwierdzenie="USUŃ ODLICZENIE 99999")
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM strata_odliczenie") == 1
    odp = _straty(klient, csrf, "odliczenie-usun", token, odliczenie_id=str(odliczenie_id),
                  potwierdzenie=f"USUŃ ODLICZENIE {odliczenie_id}")
    assert odp.status_code == 200, odp.text
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM strata_odliczenie") == 0


@pokrywa_mutacje("usun_strate")
def test_odmowa_usuniecia_straty_zwalnia_token_i_poprawka_usuwa_wiersz(klient, konto, zegar, ustawienia, baza_ksiegowa):
    _rok_z_przychodem(baza_ksiegowa, 80000)
    csrf = zaloguj(klient, zegar)
    _straty(klient, csrf, "dodaj", "token-straty-zwolnij-usun-dodaj-0123456789abcdef", rok_powstania="2025",
            kwota="100000,00", odliczono_przed="0", jednorazowe_przed_programem="nie", uwagi="")
    strata_id = baza_ksiegowa.execute("SELECT id FROM strata_z_lat").fetchone()[0]
    _straty(klient, csrf, "odlicz", "token-straty-zwolnij-usun-odlicz-0123456789abcdef",
            strata=str(strata_id), kwota="50000,00", jednorazowe="")
    token = "token-straty-zwolnij-usun-0123456789abcdef"
    zle = _straty(klient, csrf, "usun", token, strata_id=str(strata_id), potwierdzenie=f"USUŃ STRATĘ {strata_id}")
    assert "Usuń je najpierw" in zle.text
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM strata_z_lat") == 1
    odliczenie_id = baza_ksiegowa.execute("SELECT id FROM strata_odliczenie").fetchone()[0]
    _straty(klient, csrf, "odliczenie-usun", "token-straty-zwolnij-usun-odliczenie-0123456789abcdef",
            odliczenie_id=str(odliczenie_id), potwierdzenie=f"USUŃ ODLICZENIE {odliczenie_id}")
    odp = _straty(klient, csrf, "usun", token, strata_id=str(strata_id), potwierdzenie=f"USUŃ STRATĘ {strata_id}")
    assert odp.status_code == 200, odp.text
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM strata_z_lat") == 0


@pokrywa_mutacje("odlicz_strate")
def test_odliczenie_ponad_polowe_odmowa_bez_zapisu_a_w_granicy_zapisuje(
    klient, konto, zegar, ustawienia, baza_ksiegowa
):
    """Strata 100 000 zł z 2025 i dochód 80 000 zł w 2026: najwyżej 50 000 zł."""
    _rok_z_przychodem(baza_ksiegowa, 80000)
    csrf = zaloguj(klient, zegar)
    _straty(klient, csrf, "dodaj", "token-straty-odlicz-dodaj-0123456789abcdef",
            rok_powstania="2025", kwota="100000,00", odliczono_przed="0", jednorazowe_przed_programem="nie", uwagi="")
    strata_id = baza_ksiegowa.execute("SELECT id FROM strata_z_lat").fetchone()[0]

    zle = _straty(klient, csrf, "odlicz", "token-straty-odlicz-zle-0123456789abcdef",
                  strata=str(strata_id), kwota="60000,00", jednorazowe="")
    assert "najwyżej 50000,00 zł" in zle.text
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM strata_odliczenie") == 0

    dobre = _straty(klient, csrf, "odlicz", "token-straty-odlicz-dobre-0123456789abcdef",
                    strata=str(strata_id), kwota="50000,00", jednorazowe="")
    assert dobre.status_code == 200, dobre.text
    wiersz = baza_ksiegowa.execute("SELECT strata_id, rok, kwota, jednorazowe FROM strata_odliczenie").fetchone()
    assert tuple(wiersz) == (strata_id, ROK, "50000.00", 0)


@pokrywa_mutacje("usun_odliczenie_straty")
def test_usuniecie_odliczenia_wymaga_pisemnego_potwierdzenia(klient, konto, zegar, ustawienia, baza_ksiegowa):
    _rok_z_przychodem(baza_ksiegowa, 80000)
    csrf = zaloguj(klient, zegar)
    _straty(klient, csrf, "dodaj", "token-straty-usunod-dodaj-0123456789abcdef",
            rok_powstania="2025", kwota="100000,00", odliczono_przed="0", jednorazowe_przed_programem="nie", uwagi="")
    strata_id = baza_ksiegowa.execute("SELECT id FROM strata_z_lat").fetchone()[0]
    _straty(klient, csrf, "odlicz", "token-straty-usunod-odlicz-0123456789abcdef",
            strata=str(strata_id), kwota="50000,00", jednorazowe="")
    odliczenie_id = baza_ksiegowa.execute("SELECT id FROM strata_odliczenie").fetchone()[0]

    zle = _straty(klient, csrf, "odliczenie-usun", "token-straty-usunod-zle-0123456789abcdef",
                  odliczenie_id=str(odliczenie_id), potwierdzenie="usuń")
    assert zle.status_code == 400
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM strata_odliczenie") == 1

    dobre = _straty(klient, csrf, "odliczenie-usun", "token-straty-usunod-dobre-0123456789abcdef",
                    odliczenie_id=str(odliczenie_id), potwierdzenie=f"USUŃ ODLICZENIE {odliczenie_id}")
    assert dobre.status_code == 200, dobre.text
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM strata_odliczenie") == 0


@pokrywa_mutacje("usun_strate")
def test_usuniecie_straty_z_odliczeniem_odmowa_a_bez_odliczen_usuwa_wiersz(
    klient, konto, zegar, ustawienia, baza_ksiegowa
):
    _rok_z_przychodem(baza_ksiegowa, 80000)
    csrf = zaloguj(klient, zegar)
    _straty(klient, csrf, "dodaj", "token-straty-usun-dodaj-0123456789abcdef",
            rok_powstania="2025", kwota="100000,00", odliczono_przed="0", jednorazowe_przed_programem="nie", uwagi="")
    strata_id = baza_ksiegowa.execute("SELECT id FROM strata_z_lat").fetchone()[0]
    _straty(klient, csrf, "odlicz", "token-straty-usun-odlicz-0123456789abcdef",
            strata=str(strata_id), kwota="50000,00", jednorazowe="")

    odmowa = _straty(klient, csrf, "usun", "token-straty-usun-odmowa-0123456789abcdef",
                     strata_id=str(strata_id), potwierdzenie=f"USUŃ STRATĘ {strata_id}")
    assert "Usuń je najpierw" in odmowa.text
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM strata_z_lat") == 1

    odliczenie_id = baza_ksiegowa.execute("SELECT id FROM strata_odliczenie").fetchone()[0]
    _straty(klient, csrf, "odliczenie-usun", "token-straty-usun-odliczenie-0123456789abcdef",
            odliczenie_id=str(odliczenie_id), potwierdzenie=f"USUŃ ODLICZENIE {odliczenie_id}")
    dobre = _straty(klient, csrf, "usun", "token-straty-usun-dobre-0123456789abcdef",
                    strata_id=str(strata_id), potwierdzenie=f"USUŃ STRATĘ {strata_id}")
    assert dobre.status_code == 200, dobre.text
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM strata_z_lat") == 0
