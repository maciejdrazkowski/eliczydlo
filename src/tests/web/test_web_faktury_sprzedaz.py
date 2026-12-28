"""Ekran `faktury_sprzedaz` na stronie, część bez kreatora: szczegóły
z akcjami księgowymi zależnymi od toru, PDF i przerwane wysyłki do KSeF.
Każda operacja mutująca ma dowód skutku w bazie i jeden skutek na
token; pytanie do KSeF idzie wyłącznie przez kolejkę workera.

Kreator wystawienia faktury ma osobny plik testów
(`test_web_faktury_sprzedaz_kreator.py`).

MUTACJA-DOWOD: w `trasy/faktury_sprzedaz.py::zapisz_stan_recznie`
wiersz `sprawdz_potwierdzenie` zamieniony na `pass` → czerwony
`test_zapis_reczny_wymaga_pisemnego_potwierdzenia_i_pol_obowiazkowych`;
po cofnięciu zielono.
"""

from __future__ import annotations

import json
import re
from datetime import date

import httpx
import pytest
from cryptography.hazmat.primitives.asymmetric import ec

from eliczydlo.bledy import KpirError
from eliczydlo.core.transakcja import transakcja
from eliczydlo.core.sekrety import CertyfikatOffline
from eliczydlo.ksiegi import osoba
from eliczydlo.klienci import polecenia
from eliczydlo.ksef.rozstrzygnij import WynikRozstrzygniecia
from eliczydlo.podatki import profil as podatki_profil
from eliczydlo.uslugi import faktury as uslugi_faktury
from eliczydlo.uslugi import ksiegi as uslugi_ksiegi
from eliczydlo.uslugi.ksef import WynikRozstrzygnieciaProby
from eliczydlo.uslugi.faktury import OdswiezenieWizualizacji
from eliczydlo.uslugi.ksef import UzupelnienieKolumny3
from eliczydlo.worker import petla
from tests.conftest import kontekst_testowy, wstaw_rachunek_wlasny_domyslny
from tests.web import dane_testowe
from tests.web.test_web_faktury_sprzedaz_offline import _NABYWCA_NIP, _biala_lista, _zbuduj_dane
from tests.web.dane_faktur import TOKEN, liczba, wiersz, wiersze
from tests.web.mapa_pokrycia import pokrywa_mutacje
from tests.web.narzedzia_html import tekst_widoczny

DWA_TORY = pytest.mark.parametrize("forma_prawna", ["jdg", "sp_zoo"])
JDG = pytest.mark.parametrize("forma_prawna", ["jdg"])
SPOLKA = pytest.mark.parametrize("forma_prawna", ["sp_zoo"])


def _podstawa(csrf: str, token: str = TOKEN) -> dict[str, str]:
    return {"csrf": csrf, "token_operacji": token}


def _przygotuj_ksiegi_spolki(baza) -> None:
    kontekst = kontekst_testowy("przygotowanie ksiąg")
    uslugi_ksiegi.otworz_okres_obrotowy(baza, kontekst=kontekst, nazwa="2026", data_od=date(2026, 1, 1), data_do=date(2026, 12, 31))
    osoba.ustal(baza, nazwa="Anna Testowa", od=date(2026, 1, 1))
    uslugi_ksiegi.zasiej_plan_kont(baza, kontekst=kontekst, obowiazuje_od=date(2026, 1, 1))


def _zasiej(ustawienia, baza, forma_prawna: str) -> tuple[int, int]:
    """Dwie faktury z `dane_testowe` (przyjęta z numerem KSeF, ale bez wpisu w
    księgach, i przerwany szkic); zwraca ich id."""
    if forma_prawna == "jdg":
        dane_testowe.zasiej_kpir(ustawienia.cfg, baza)
    else:
        _przygotuj_ksiegi_spolki(baza)
    dane_testowe.zasiej_faktury_sprzedazy(baza)
    ids = [w[0] for w in baza.execute("SELECT id FROM faktura_sprzedazy ORDER BY nr_w_roku").fetchall()]
    if forma_prawna == "sp_zoo":
        # dekret wskazuje dowód w rejestrze dokumentów (stan po `faktury.wystaw`)
        for faktura_id, numer in baza.execute("SELECT id, numer FROM faktura_sprzedazy").fetchall():
            baza.execute(
                "INSERT INTO dokument (rodzaj, numer_dokumentu, sciezka, zrodlo, encja_typ, encja_id) "
                "VALUES ('faktura_sprzedazy', ?, ?, 'wystawienie', 'faktura_sprzedazy', ?)",
                (numer, f"sprzedaz-{faktura_id}.xml", faktura_id),
            )
        baza.commit()
    return ids[0], ids[1]


@DWA_TORY
def test_szczegoly_pokazuja_akcje_wlasciwe_dla_toru_i_braku_ksiegowania(
    klient, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna
):
    przyjeta, _ = _zasiej(ustawienia, baza_ksiegowa, forma_prawna)
    wiersze_adaptera = polecenia.pobierz_faktury_sprzedazy(
        ustawienia.cfg, baza_ksiegowa, 2026, kontekst=kontekst_testowy()
    )
    brak = next(w for w in wiersze_adaptera if w.id == przyjeta).braki_ksiegowania

    odp = klient.get(f"/faktury-sprzedaz/{przyjeta}?rok=2026")

    assert odp.status_code == 200, odp.text
    tekst = tekst_widoczny(odp.text)
    assert bool(brak) == ("Dokończ księgowanie" in tekst)
    assert ("Zadekretuj" in tekst) == (forma_prawna == "sp_zoo")
    assert (f"BRAK: {brak}" in tekst) if brak else ("komplet" in tekst)


def test_lista_pokazuje_brutto_faktury_walutowej_w_jej_walucie(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    """Przyjęta faktura po przeprzełączeniu na EUR ma brutto 20 000,00 EUR (dane zasiewu), a krajowa
    robocza 1 000,00 zł zostaje w złotych. Przed poprawką każda kwota dostała napis zł, bez waluty faktury."""
    dane_testowe.zasiej_faktury_sprzedazy(baza_ksiegowa)
    baza_ksiegowa.execute("UPDATE faktura_sprzedazy SET waluta = 'EUR' WHERE nr_ksef = 'KSEF-SPRZEDAZ-1'")
    baza_ksiegowa.commit()

    tekst = tekst_widoczny(klient.get("/faktury-sprzedaz?rok=2026").text)

    assert "20\u202f000,00 EUR" in tekst
    assert "20\u202f000,00 zł" not in tekst
    assert "1\u202f000,00 zł" in tekst


@pytest.mark.parametrize(
    ("towar_zal15", "rodzaj"),
    [(None, "nie podano"), (1, "towar"), (0, "usługa")],
)
def test_sekcja_rodzaju_zal15_listuje_pozycje_wystawionej_faktury(
    klient, csrf_sesji, baza_ksiegowa, towar_zal15, rodzaj
):
    """N6: karta wystawionej faktury z pozycją z załącznikiem nr 15 pokazuje sekcję rodzaju z tą pozycją i jej obecnym
    rodzajem. Listy nie filtruje szablon: przychodzi z trasy, a bez oznaczenia pisze „nie podano”."""
    dane_testowe.zasiej_faktury_sprzedazy(baza_ksiegowa)
    przyjeta = baza_ksiegowa.execute("SELECT id FROM faktura_sprzedazy WHERE status = 'przyjeta'").fetchone()[0]
    baza_ksiegowa.execute(
        "UPDATE pozycja_faktury_sprzedazy SET towar_zal15 = ? WHERE faktura_id = ?", (towar_zal15, przyjeta)
    )
    baza_ksiegowa.commit()

    odp = klient.get(f"/faktury-sprzedaz/{przyjeta}?rok=2026")

    assert odp.status_code == 200, odp.text
    tekst = tekst_widoczny(odp.text)
    assert "Rodzaj pozycji z załącznika nr 15" in tekst
    assert f"Pozycja 1: Laptop, obecny rodzaj: {rodzaj}" in tekst
    assert re.search(rf'action="/faktury-sprzedaz/{przyjeta}/rodzaj-zal15["?]', odp.text)


def test_sekcji_rodzaju_zal15_nie_ma_na_szkicu_i_na_fakturze_bez_zalacznika_15(klient, csrf_sesji, baza_ksiegowa):
    """Szkic nie wchodzi do obrotu, więc rodzaju do oznaczenia nie ma (mimo pozycji z zał. 15). Wystawiona faktura
    bez takiej pozycji też nie dostaje sekcji."""
    dane_testowe.zasiej_faktury_sprzedazy(baza_ksiegowa)
    szkic, przyjeta = (
        baza_ksiegowa.execute("SELECT id FROM faktura_sprzedazy WHERE status = 'robocza'").fetchone()[0],
        baza_ksiegowa.execute("SELECT id FROM faktura_sprzedazy WHERE status = 'przyjeta'").fetchone()[0],
    )
    baza_ksiegowa.execute("UPDATE pozycja_faktury_sprzedazy SET zalacznik_15 = 0 WHERE faktura_id = ?", (przyjeta,))
    baza_ksiegowa.commit()

    for faktura_id in (szkic, przyjeta):
        odp = klient.get(f"/faktury-sprzedaz/{faktura_id}?rok=2026")
        assert odp.status_code == 200, odp.text
        assert "Rodzaj pozycji z załącznika nr 15" not in tekst_widoczny(odp.text)
        assert "rodzaj-zal15" not in odp.text


@pokrywa_mutacje("ustaw_rodzaj_zal15_faktury")
def test_rodzaj_zal15_ze_strony_zapisuje_pozycje_i_dziennik_a_odmowa_nic_nie_zmienia(
    klient, csrf_sesji, baza_ksiegowa
):
    """Formularz karty faktury zapisuje rodzaj przy pozycji 1 i jeden wpis dziennika, a pozycja spoza faktury to
    odmowa bez zapisu."""
    dane_testowe.zasiej_faktury_sprzedazy(baza_ksiegowa)
    przyjeta = baza_ksiegowa.execute("SELECT id FROM faktura_sprzedazy WHERE status = 'przyjeta'").fetchone()[0]
    baza_ksiegowa.execute("UPDATE pozycja_faktury_sprzedazy SET towar_zal15 = NULL WHERE faktura_id = ?", (przyjeta,))
    baza_ksiegowa.commit()
    rodzaj = "SELECT towar_zal15 FROM pozycja_faktury_sprzedazy WHERE faktura_id = ? AND lp = 1"
    wpisy = "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'faktura_rodzaj_zal15'"
    adres = f"/faktury-sprzedaz/{przyjeta}/rodzaj-zal15"

    odp = klient.post(adres, data={**_podstawa(csrf_sesji), "lp": "1", "rodzaj": "towar"})

    assert odp.status_code == 200, odp.text
    assert "pozycja 1 oznaczona jako towar z załącznika nr 15" in tekst_widoczny(odp.text)
    assert baza_ksiegowa.execute(rodzaj, (przyjeta,)).fetchone()[0] == 1
    assert baza_ksiegowa.execute(wpisy).fetchone()[0] == 1

    odmowa = klient.post(adres, data={**_podstawa(csrf_sesji, TOKEN + "b"), "lp": "7", "rodzaj": "usluga"})

    assert "oznaczona jako" not in tekst_widoczny(odmowa.text)
    assert baza_ksiegowa.execute(rodzaj, (przyjeta,)).fetchone()[0] == 1
    assert baza_ksiegowa.execute(wpisy).fetchone()[0] == 1


def test_nieznana_faktura_sprzedazy_to_404(klient, csrf_sesji):
    assert klient.get("/faktury-sprzedaz/999?rok=2026").status_code == 404


# --- PDF ----------------------------------------------------------------


def test_pdf_faktury_idzie_jako_zalacznik_a_obcy_plik_to_403(klient, csrf_sesji, ustawienia, baza_ksiegowa, tmp_path_factory):
    dane_testowe.zasiej_faktury_sprzedazy(baza_ksiegowa)
    (id_faktury,) = baza_ksiegowa.execute("SELECT id FROM faktura_sprzedazy ORDER BY nr_w_roku LIMIT 1").fetchone()
    katalog = ustawienia.cfg.sciezka("biezace") / "2026" / "sprzedaz"
    katalog.mkdir(parents=True, exist_ok=True)
    pdf = katalog / "faktura.pdf"
    pdf.write_bytes(b"%PDF-1.4 test")
    baza_ksiegowa.execute("UPDATE faktura_sprzedazy SET sciezka_pdf = ? WHERE id = ?", (str(pdf), id_faktury))
    baza_ksiegowa.commit()

    odp = klient.get(f"/faktury-sprzedaz/{id_faktury}/pdf")
    assert odp.status_code == 200 and odp.content == b"%PDF-1.4 test"
    assert odp.headers["content-disposition"].startswith("attachment")

    obcy = tmp_path_factory.mktemp("obcy") / "cudzy.pdf"
    obcy.write_bytes(b"%PDF-1.4 obcy")
    baza_ksiegowa.execute("UPDATE faktura_sprzedazy SET sciezka_pdf = ? WHERE id = ?", (str(obcy), id_faktury))
    baza_ksiegowa.commit()
    assert klient.get(f"/faktury-sprzedaz/{id_faktury}/pdf").status_code == 403


def test_faktura_bez_pdf_to_404(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    dane_testowe.zasiej_faktury_sprzedazy(baza_ksiegowa)
    (id_faktury,) = baza_ksiegowa.execute("SELECT id FROM faktura_sprzedazy ORDER BY nr_w_roku LIMIT 1").fetchone()
    assert klient.get(f"/faktury-sprzedaz/{id_faktury}/pdf").status_code == 404


# --- dokończ księgowanie ------------------------------------------------


_CERTYFIKAT_KOD_II = CertyfikatOffline(klucz=ec.generate_private_key(ec.SECP256R1()), numer_seryjny="5EF1A2B3")


def _faktura_offline_bez_wpisu_kpir(cfg, baza, monkeypatch) -> int:
    """Faktura offline wystawiona z odmową KPiR po wystawieniu: XML jest zapisany, wpisu KPiR nie ma. Dokończenie
    dopisuje wpis i PDF. PDF offline bez numeru KSeF wymaga certyfikatu KOD II, który scena wczytuje dopiero przed
    dokończeniem, więc domknięcie kończy się PDF-em, a nie odmową."""

    def odmowa_kpir(*_argumenty, **_nadpisania):
        raise KpirError("test: zaksięgowanie przychodu padło po wystawieniu")

    wstaw_rachunek_wlasny_domyslny(baza)
    with pytest.MonkeyPatch.context() as tylko_wystawienie:
        tylko_wystawienie.setattr(uslugi_faktury, "zaksieguj_przychod_z_faktury", odmowa_kpir)
        with httpx.Client(transport=httpx.MockTransport(_biala_lista)) as klient_bl:
            wynik = uslugi_faktury.wystaw_i_zaksieguj(
                cfg,
                baza,
                _zbuduj_dane,
                kontekst=kontekst_testowy(),
                rok=2026,
                nabywca_nip=_NABYWCA_NIP,
                tryb="offline",
                http=klient_bl,
            )
    assert wynik.odmowa_kpir is not None
    monkeypatch.setattr(
        uslugi_faktury, "wczytaj_certyfikat_offline_ksef", lambda _cfg, _srodowisko: _CERTYFIKAT_KOD_II
    )
    return int(wynik.wystawienie.faktura_id)


@pokrywa_mutacje("dokoncz_ksiegowanie")
@JDG
def test_dokonczenie_ksiegowania_w_kpir_dopisuje_wpis_i_zamyka_braki_jeden_raz_na_token(
    klient, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna, monkeypatch
):
    _zasiej(ustawienia, baza_ksiegowa, forma_prawna)
    przyjeta = _faktura_offline_bez_wpisu_kpir(ustawienia.cfg, baza_ksiegowa, monkeypatch)
    przed = liczba(ustawienia, "SELECT count(*) FROM kpir_wpis")

    pierwszy = klient.post(f"/faktury-sprzedaz/{przyjeta}/dokoncz", data=_podstawa(csrf_sesji))
    drugi = klient.post(f"/faktury-sprzedaz/{przyjeta}/dokoncz", data=_podstawa(csrf_sesji))

    assert pierwszy.status_code == drugi.status_code == 200, pierwszy.text
    assert liczba(ustawienia, "SELECT count(*) FROM kpir_wpis") == przed + 1
    zostaly = [
        w.braki_ksiegowania
        for w in polecenia.pobierz_faktury_sprzedazy(ustawienia.cfg, baza_ksiegowa, 2026, kontekst=kontekst_testowy())
        if w.id == przyjeta
    ]
    assert zostaly == [""]
    assert "nic nie zapisano drugi raz" in drugi.text


@pokrywa_mutacje("dokoncz_ksiegowanie")
@SPOLKA
def test_dokonczenie_w_ksiegach_wymaga_terminu_i_zaklada_dekret(
    klient, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna
):
    przyjeta, _ = _zasiej(ustawienia, baza_ksiegowa, forma_prawna)
    odmowa = klient.post(f"/faktury-sprzedaz/{przyjeta}/dokoncz", data=_podstawa(csrf_sesji))
    assert odmowa.status_code == 400 and "Podaj termin płatności" in odmowa.text
    assert liczba(ustawienia, "SELECT count(*) FROM dekret") == 0

    zly = klient.post(f"/faktury-sprzedaz/{przyjeta}/dokoncz", data={**_podstawa(csrf_sesji), "termin": "jutro"})
    assert zly.status_code == 400

    odp = klient.post(f"/faktury-sprzedaz/{przyjeta}/dokoncz", data={**_podstawa(csrf_sesji), "termin": "2026-09-04"})
    assert odp.status_code == 200, odp.text
    assert liczba(ustawienia, "SELECT count(*) FROM dekret") == 1
    assert wiersze(ustawienia, "SELECT termin FROM rozrachunek") == [("2026-09-04",)]


@pokrywa_mutacje("dokoncz_ksiegowanie")
@SPOLKA
def test_dokonczenie_bez_gtu_z_pustym_polem_kodow_domyka_ksiegi(
    klient, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna
):
    """Faktura bez zapisanych GTU i TP. Przeglądarka wysyła `gtu=""` i `bez_gtu=1`: pusty napis w kodach to
    „bez GTU”, więc dokończenie zapisuje dekret i rejestr VAT. Przed poprawką FastAPI zamieniał pusty `gtu`
    na brak pola i trasa odmawiała 400 z komunikatem o niekompletnym formularzu, zanim doszła do `bez_gtu`."""
    przyjeta, _ = _zasiej(ustawienia, baza_ksiegowa, forma_prawna)
    baza_ksiegowa.execute("UPDATE faktura_sprzedazy SET gtu = NULL, tp = NULL WHERE id = ?", (przyjeta,))
    baza_ksiegowa.commit()
    dane = {**_podstawa(csrf_sesji), "termin": "2026-09-04", "gtu": "", "bez_gtu": "1"}

    # Bez TP formularz jest niekompletny: odmowa przed zapisem, bez wiersza w rejestrze.
    bez_tp = klient.post(f"/faktury-sprzedaz/{przyjeta}/dokoncz", data=dane)
    assert bez_tp.status_code == 400 and "niekompletny" in bez_tp.text
    assert liczba(ustawienia, "SELECT count(*) FROM rejestr_vat_sprzedaz WHERE faktura_sprzedazy_id = ?", (przyjeta,)) == 0

    odp = klient.post(f"/faktury-sprzedaz/{przyjeta}/dokoncz", data={**dane, "tp": "nie"})

    assert odp.status_code == 200, odp.text
    assert wiersz(ustawienia, "SELECT gtu, tp FROM faktura_sprzedazy WHERE id = ?", (przyjeta,)) == ("", 0)
    assert liczba(ustawienia, "SELECT count(*) FROM rejestr_vat_sprzedaz WHERE faktura_sprzedazy_id = ?", (przyjeta,)) == 1
    zostaly = [
        w.braki_ksiegowania
        for w in polecenia.pobierz_faktury_sprzedazy(ustawienia.cfg, baza_ksiegowa, 2026, kontekst=kontekst_testowy())
        if w.id == przyjeta
    ]
    # Dekret i rejestr VAT są. Faktura z tej sceny nie ma zapisanego XML, więc zostaje tylko PDF, którego nie ma
    # z czego odtworzyć.
    assert zostaly == [uslugi_faktury.BRAK_PDF_LUB_EKSPORT]


@pokrywa_mutacje("dokoncz_ksiegowanie")
@JDG
def test_odmowa_dokonczenia_zwalnia_token(klient, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna):
    """Szkic nie ma niedokończonego księgowania, więc dokończenie odmawia przed zapisem. Odmowa zwalnia token:
    druga próba tym samym tokenem odmawia jeszcze raz, zamiast wrócić jako powtórka."""
    _przyjeta, szkic = _zasiej(ustawienia, baza_ksiegowa, forma_prawna)
    adres = f"/faktury-sprzedaz/{szkic}/dokoncz"
    token = "odmowa-dokonczenia-0001"

    # Zasiew JDG wpisuje własną historię KPiR, więc odmowa ma nie dopisać ani jednego wiersza ponad stan sprzed.
    kpir_przed = liczba(ustawienia, "SELECT count(*) FROM kpir_wpis")
    pierwsza = klient.post(adres, data=_podstawa(csrf_sesji, token=token))
    druga = klient.post(adres, data=_podstawa(csrf_sesji, token=token))

    assert "nie ma niedokończonego księgowania" in pierwsza.text
    assert "nie ma niedokończonego księgowania" in druga.text
    assert "nic nie zapisano drugi raz" not in druga.text
    assert liczba(ustawienia, "SELECT count(*) FROM kpir_wpis") == kpir_przed


@pokrywa_mutacje("dokoncz_ksiegowanie")
@JDG
def test_odmowa_kpir_przy_dokonczeniu_bez_zapisu_nie_mowi_dokonczono(
    klient, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna, monkeypatch
):
    """KPiR odmawia i nic nie zostaje zapisane: odpowiedź to odmowa, bez słowa „Dokończono”. Ten sam token po
    usunięciu przyczyny wykonuje dokończenie od nowa i zapisuje wpis. Usługę zastępuje atrapa z wynikiem."""
    from types import SimpleNamespace

    from eliczydlo.klienci import polecenia as klienckie

    przyjeta, _ = _zasiej(ustawienia, baza_ksiegowa, forma_prawna)
    adres = f"/faktury-sprzedaz/{przyjeta}/dokoncz"
    token = "odmowa-kpir-dokonczenia-0001"
    odpowiedzi = iter(
        [
            SimpleNamespace(
                faktura=SimpleNamespace(brak_kpir=True, brak_rejestru_vat=True),
                kpir_wpis_id=None, dekret_id=None, rejestr_vat_id=None,
                odmowa_kpir="Miesiąc zamknięty.", nie_dokonczono=None, wizualizacja=None,
            ),
            SimpleNamespace(
                faktura=SimpleNamespace(brak_kpir=True, brak_rejestru_vat=True),
                kpir_wpis_id=17, dekret_id=None, rejestr_vat_id=None,
                odmowa_kpir=None, nie_dokonczono=None, wizualizacja=None,
            ),
        ]
    )
    monkeypatch.setattr(klienckie, "dokoncz_ksiegowanie", lambda *_a, **_k: next(odpowiedzi))

    pierwsza = klient.post(adres, data=_podstawa(csrf_sesji, token=token))
    assert "NIE domknięto: KPiR odmówił. Miesiąc zamknięty." in pierwsza.text
    assert "Dokończono" not in pierwsza.text

    druga = klient.post(adres, data=_podstawa(csrf_sesji, token=token))
    assert "Dokończono księgowanie: wpis KPiR id=17." in druga.text
    assert "nic nie zapisano drugi raz" not in druga.text


# --- zadekretuj ---------------------------------------------------------


@pokrywa_mutacje("zadekretuj_fakture_sprzedazy")
@SPOLKA
def test_dekretacja_sprzedazy_zostawia_dekret_jeden_raz_na_token(
    klient, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna
):
    przyjeta, _ = _zasiej(ustawienia, baza_ksiegowa, forma_prawna)
    # Konto inne niż domyślne 700: po stronie Ma ma zapisać się właśnie 701, a nie schemat.
    dane = {**_podstawa(csrf_sesji), "konto_przychodu": "701", "termin": "2026-09-04"}

    pierwszy = klient.post(f"/faktury-sprzedaz/{przyjeta}/zadekretuj", data=dane)
    drugi = klient.post(f"/faktury-sprzedaz/{przyjeta}/zadekretuj", data=dane)

    assert pierwszy.status_code == drugi.status_code == 200, pierwszy.text
    assert liczba(ustawienia, "SELECT count(*) FROM dekret") == 1
    assert liczba(ustawienia, "SELECT count(*) FROM zapis WHERE konto_numer = '701' AND strona = 'Ma'") == 1
    assert liczba(ustawienia, "SELECT count(*) FROM zapis WHERE konto_numer = '700'") == 0
    assert wiersze(ustawienia, "SELECT termin FROM rozrachunek") == [("2026-09-04",)]
    assert "Zadekretowano: dekret" in pierwszy.text
    assert "nic nie zapisano drugi raz" in drugi.text


@SPOLKA
def test_dekretacja_sprzedazy_wymaga_konta_i_terminu(klient, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna):
    przyjeta, _ = _zasiej(ustawienia, baza_ksiegowa, forma_prawna)
    for zmiana, zdanie in (
        ({"konto_przychodu": " "}, "Podaj konto przychodu"),
        ({"termin": ""}, "Podaj termin płatności"),
        ({"termin": "jutro"}, "RRRR-MM-DD"),
    ):
        dane = {**_podstawa(csrf_sesji), "konto_przychodu": "700", "termin": "2026-09-04", **zmiana}
        odp = klient.post(f"/faktury-sprzedaz/{przyjeta}/zadekretuj", data=dane)
        assert odp.status_code == 400 and zdanie in odp.text, (zmiana, odp.text)
    assert liczba(ustawienia, "SELECT count(*) FROM dekret") == 0


@JDG
def test_jdg_nie_ma_dekretacji_sprzedazy(klient, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna):
    przyjeta, _ = _zasiej(ustawienia, baza_ksiegowa, forma_prawna)
    dane = {**_podstawa(csrf_sesji), "konto_przychodu": "700", "termin": "2026-09-04"}
    assert klient.post(f"/faktury-sprzedaz/{przyjeta}/zadekretuj", data=dane).status_code == 404


@pokrywa_mutacje("zadekretuj_fakture_sprzedazy")
@SPOLKA
def test_odmowa_dekretacji_zwalnia_token_i_poprawiony_termin_wykonuje_sie_tym_samym_tokenem(
    klient, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna
):
    """Termin przed datą sprzedaży odmawia przed zapisem (`ksiegi.termin_przed_sprzedaza`), więc zwalnia token.
    Poprawiony termin tym samym tokenem zadekretuje fakturę; bez zwolnienia druga próba wróciłaby jako powtórka odmowy."""
    przyjeta, _ = _zasiej(ustawienia, baza_ksiegowa, forma_prawna)
    adres = f"/faktury-sprzedaz/{przyjeta}/zadekretuj"

    zly = {**_podstawa(csrf_sesji), "konto_przychodu": "700", "termin": "2000-01-01"}
    odmowa = klient.post(adres, data=zly)
    assert "jest wcześniejszy niż data sprzedaży" in odmowa.text
    assert liczba(ustawienia, "SELECT count(*) FROM dekret") == 0

    poprawiony = {**_podstawa(csrf_sesji), "konto_przychodu": "700", "termin": "2026-09-04"}
    odp = klient.post(adres, data=poprawiony)
    assert "Zadekretowano: dekret" in odp.text
    assert "nic nie zapisano drugi raz" not in odp.text
    assert liczba(ustawienia, "SELECT count(*) FROM dekret") == 1


# --- przerwane wysyłki --------------------------------------------------


def _otwarta_proba(ustawienia, baza, forma_prawna: str) -> tuple[int, int, str]:
    """Otwarta próba dla przerwanego szkicu; zwraca (id próby, id faktury, numer)."""
    _, szkic = _zasiej(ustawienia, baza, forma_prawna)
    (numer,) = baza.execute("SELECT numer FROM faktura_sprzedazy WHERE id = ?", (szkic,)).fetchone()
    kursor = baza.execute(
        "INSERT INTO proba_wysylki_ksef (faktura_id, srodowisko, rozpoczeto_ts) "
        "VALUES (?, 'test', '2026-08-20T10:00:00.000Z')",
        (szkic,),
    )
    baza.commit()
    return int(kursor.lastrowid or 0), szkic, numer


@DWA_TORY
def test_lista_prob_rowna_sie_adapterowi_a_licznik_jest_na_liscie_faktur(
    klient, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna
):
    proba, _, numer = _otwarta_proba(ustawienia, baza_ksiegowa, forma_prawna)
    otwarte = polecenia.pobierz_otwarte_proby_ksef(ustawienia.cfg, baza_ksiegowa, kontekst=kontekst_testowy())
    assert [p["proba_id"] for p in otwarte] == [proba]

    odp = klient.get("/faktury-sprzedaz/proby")

    assert odp.status_code == 200, odp.text
    tekst = tekst_widoczny(odp.text)
    assert f"{numer} (status: robocza)" in tekst
    assert "Przerwane wysyłki do KSeF (1)" in tekst_widoczny(klient.get("/faktury-sprzedaz?rok=2026").text)


@pokrywa_mutacje("rozstrzygnij_probe_ksef")
@DWA_TORY
def test_zapytanie_ksef_idzie_przez_kolejke_jeden_raz_na_token(
    klient, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna
):
    proba, _, _ = _otwarta_proba(ustawienia, baza_ksiegowa, forma_prawna)
    pierwszy = klient.post(f"/faktury-sprzedaz/proby/{proba}/zapytaj", data=_podstawa(csrf_sesji))
    drugi = klient.post(f"/faktury-sprzedaz/proby/{proba}/zapytaj", data=_podstawa(csrf_sesji))

    assert pierwszy.status_code == drugi.status_code == 200, pierwszy.text
    zadania = wiersze(ustawienia, "SELECT rodzaj, stan, parametry FROM kolejka_zadan")
    assert [(r, s) for r, s, _ in zadania] == [("ksef_rozstrzygnij_probe", "oczekuje")]
    assert json.loads(zadania[0][2]) == {"proba_id": proba}
    # strona nie zmieniła stanu próby: to robi dopiero worker
    assert liczba(ustawienia, "SELECT count(*) FROM proba_wysylki_ksef WHERE zakonczono_ts IS NULL") == 1


def test_zapytanie_o_nieistniejaca_probe_to_404_i_nic_nie_zlecono(klient, csrf_sesji, ustawienia):
    assert klient.post("/faktury-sprzedaz/proby/999/zapytaj", data=_podstawa(csrf_sesji)).status_code == 404
    assert liczba(ustawienia, "SELECT count(*) FROM kolejka_zadan") == 0


def test_cala_droga_zapytania_worker_i_zdanie_o_stanie_faktury(
    klient, csrf_sesji, ustawienia, baza_ksiegowa, monkeypatch
):
    proba, faktura, numer = _otwarta_proba(ustawienia, baza_ksiegowa, "jdg")

    def adapter(cfg, conn, proba_id, *, kontekst, client=None):
        return WynikRozstrzygnieciaProby(
            rozstrzygniecie=WynikRozstrzygniecia(
                proba_id=proba_id,
                faktura_id=faktura,
                numer=numer,
                wynik="nie_doszla",
                nr_ksef=None,
                powod="KSeF nie zna tego dokumentu.",
                reczne=False,
            ),
            kpir=UzupelnienieKolumny3(),
            wizualizacja=OdswiezenieWizualizacji(),
        )

    monkeypatch.setattr(polecenia, "rozstrzygnij_probe_ksef", adapter)
    odp = klient.post(f"/faktury-sprzedaz/proby/{proba}/zapytaj", data=_podstawa(csrf_sesji))
    zadanie = petla.obsluz_jedno(ustawienia.cfg, baza_ksiegowa)
    assert zadanie is not None and zadanie.stan == "zakonczone", zadanie

    token = odp.text.split("/zadania/")[1].split('"')[0]
    tekst = tekst_widoczny(klient.get(f"/zadania/{token}").text)
    assert f"Faktury {numer} NIE MA w KSeF." in tekst and "fakturę można wysłać ponownie" in tekst


def _dane_zapisu(csrf: str, numer: str, **zmiany: str) -> dict[str, str]:
    dane = {
        **_podstawa(csrf),
        "stan": "nie_doszla",
        "nr_ksef": "",
        "uzasadnienie": "Sprawdziłem w aplikacji KSeF, faktury nie ma.",
        "potwierdzenie": f"ZAPISZ STAN {numer}",
    }
    dane.update(zmiany)
    return dane


@pokrywa_mutacje("rozstrzygnij_probe_ksef_recznie")
@DWA_TORY
def test_zapis_reczny_zamyka_probe_i_zostawia_slad_w_dzienniku_jeden_raz_na_token(
    klient, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna
):
    proba, _, numer = _otwarta_proba(ustawienia, baza_ksiegowa, forma_prawna)
    dane = _dane_zapisu(csrf_sesji, numer)

    pierwszy = klient.post(f"/faktury-sprzedaz/proby/{proba}/zapisz", data=dane)
    drugi = klient.post(f"/faktury-sprzedaz/proby/{proba}/zapisz", data=dane)

    assert pierwszy.status_code == drugi.status_code == 200, pierwszy.text
    assert liczba(ustawienia, "SELECT count(*) FROM proba_wysylki_ksef WHERE zakonczono_ts IS NULL") == 0
    assert liczba(ustawienia, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'faktura_proba_rozstrzygnieta_recznie'") == 1
    assert "nic nie zapisano drugi raz" in drugi.text


@DWA_TORY
def test_zapis_reczny_doszla_wymaga_numeru_ksef_i_zapisuje_go(
    klient, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna
):
    proba, faktura, numer = _otwarta_proba(ustawienia, baza_ksiegowa, forma_prawna)
    bez_numeru = klient.post(
        f"/faktury-sprzedaz/proby/{proba}/zapisz", data=_dane_zapisu(csrf_sesji, numer, stan="doszla", nr_ksef=" ")
    )
    assert bez_numeru.status_code == 400 and "numeru KSeF" in bez_numeru.text
    assert liczba(ustawienia, "SELECT count(*) FROM proba_wysylki_ksef WHERE zakonczono_ts IS NULL") == 1

    odp = klient.post(
        f"/faktury-sprzedaz/proby/{proba}/zapisz",
        data=_dane_zapisu(csrf_sesji, numer, stan="doszla", nr_ksef="1122003017-20260701-0A1B2C3D4E5F-BD"),
    )
    assert odp.status_code == 200, odp.text
    assert wiersz(ustawienia, "SELECT nr_ksef FROM faktura_sprzedazy WHERE id = ?", (faktura,)) == ("1122003017-20260701-0A1B2C3D4E5F-BD",)


@DWA_TORY
def test_zapis_reczny_wymaga_pisemnego_potwierdzenia_i_pol_obowiazkowych(
    klient, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna
):
    proba, _, numer = _otwarta_proba(ustawienia, baza_ksiegowa, forma_prawna)
    for zmiana in (
        {"potwierdzenie": ""},
        {"potwierdzenie": "zapisz stan"},
        {"stan": ""},
        {"uzasadnienie": "  "},
    ):
        odp = klient.post(f"/faktury-sprzedaz/proby/{proba}/zapisz", data=_dane_zapisu(csrf_sesji, numer, **zmiana))
        assert odp.status_code == 400, (zmiana, odp.text)
    assert liczba(ustawienia, "SELECT count(*) FROM proba_wysylki_ksef WHERE zakonczono_ts IS NULL") == 1
    # poprawny formularz przechodzi: odmowy wynikały z pól, nie z próby
    assert klient.post(f"/faktury-sprzedaz/proby/{proba}/zapisz", data=_dane_zapisu(csrf_sesji, numer)).status_code == 200


def _dane_zajety(csrf: str, numer: str, **zmiany: str) -> dict[str, str]:
    dane = {
        **_podstawa(csrf),
        "uzasadnienie": "Sprawdziłem w aplikacji KSeF, pod numerem jest inny dokument.",
        "potwierdzenie": f"ODRZUĆ NUMER {numer}",
    }
    dane.update(zmiany)
    return dane


@pokrywa_mutacje("odrzuc_numer_zajety")
@DWA_TORY
def test_numer_zajety_odrzuca_fakture_tylko_po_440_i_z_potwierdzeniem(
    klient, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna
):
    proba, faktura, numer = _otwarta_proba(ustawienia, baza_ksiegowa, forma_prawna)
    # Bez odpowiedzi 440 w próbie strona nic nie zmienia, nawet z poprawnym potwierdzeniem.
    klient.post(f"/faktury-sprzedaz/proby/{proba}/numer-zajety", data=_dane_zajety(csrf_sesji, numer))
    assert liczba(ustawienia, "SELECT count(*) FROM proba_wysylki_ksef WHERE zakonczono_ts IS NULL") == 1
    assert wiersz(ustawienia, "SELECT status FROM faktura_sprzedazy WHERE id = ?", (faktura,)) != ("odrzucona",)

    # Próba z 440 (tak zapisuje ją wysyłka): pisemne potwierdzenie jest obowiązkowe.
    baza_ksiegowa.execute(
        "UPDATE proba_wysylki_ksef SET szczegoly = 'ksef.duplikat_w_ksef: KSeF uznał fakturę za duplikat' WHERE id = ?",
        (proba,),
    )
    baza_ksiegowa.commit()
    zle = klient.post(
        f"/faktury-sprzedaz/proby/{proba}/numer-zajety",
        data=_dane_zajety(csrf_sesji, numer, potwierdzenie="odrzuc"),
    )
    assert zle.status_code == 400, zle.text
    assert liczba(ustawienia, "SELECT count(*) FROM proba_wysylki_ksef WHERE zakonczono_ts IS NULL") == 1

    odp = klient.post(f"/faktury-sprzedaz/proby/{proba}/numer-zajety", data=_dane_zajety(csrf_sesji, numer))
    assert odp.status_code == 200, odp.text
    assert liczba(ustawienia, "SELECT count(*) FROM proba_wysylki_ksef WHERE zakonczono_ts IS NULL") == 0
    assert wiersz(ustawienia, "SELECT status FROM faktura_sprzedazy WHERE id = ?", (faktura,)) == ("odrzucona",)
    assert liczba(ustawienia, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'faktura_numer_zajety_recznie'") == 1


# --- wysyłka e-mailem ----------------------------------------------------


def _email(csrf: str, **zmiany: str) -> dict[str, str]:
    dane = {**_podstawa(csrf), "odbiorcy": "nabywca@example.test", "tresc": ""}
    dane.update(zmiany)
    return dane


@pokrywa_mutacje("wyslij_fakture_email")
@DWA_TORY
def test_email_z_strony_to_wiersz_kolejki_faktura_email_jeden_raz_na_token(
    klient, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna
):
    przyjeta, _ = _zasiej(ustawienia, baza_ksiegowa, forma_prawna)
    dane = _email(csrf_sesji, tresc="Proszę o potwierdzenie odbioru")

    pierwszy = klient.post(f"/faktury-sprzedaz/{przyjeta}/email", data=dane)
    drugi = klient.post(f"/faktury-sprzedaz/{przyjeta}/email", data=dane)

    assert pierwszy.status_code == drugi.status_code == 200, pierwszy.text
    zadania = wiersze(ustawienia, "SELECT rodzaj, stan, parametry FROM kolejka_zadan")
    assert [(r, s) for r, s, _ in zadania] == [("faktura_email", "oczekuje")]
    assert json.loads(zadania[0][2]) == {
        "faktura_id": przyjeta,
        "odbiorcy": ["nabywca@example.test"],
        "tresc": "Proszę o potwierdzenie odbioru",
    }
    # zlecenie zostawia ślad w dzienniku zdarzeń, ale list wysyła dopiero worker
    assert liczba(ustawienia, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'kolejka_zlecono'") == 1
    assert liczba(ustawienia, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'faktura_email_wyslana'") == 0


@DWA_TORY
def test_email_rozdziela_odbiorcow_z_jednego_pola(klient, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna):
    przyjeta, _ = _zasiej(ustawienia, baza_ksiegowa, forma_prawna)
    odp = klient.post(
        f"/faktury-sprzedaz/{przyjeta}/email",
        data=_email(csrf_sesji, odbiorcy="ksiegowa@example.test, nabywca@example.test;;biuro@example.test"),
    )
    assert odp.status_code == 200, odp.text
    (parametry,) = wiersze(ustawienia, "SELECT parametry FROM kolejka_zadan")
    assert json.loads(parametry[0])["odbiorcy"] == ["ksiegowa@example.test", "nabywca@example.test", "biuro@example.test"]


@DWA_TORY
def test_email_bez_odbiorcow_to_400_bez_zadania(klient, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna):
    przyjeta, _ = _zasiej(ustawienia, baza_ksiegowa, forma_prawna)
    for puste in ("", "   ", ", ; ,"):
        odp = klient.post(f"/faktury-sprzedaz/{przyjeta}/email", data=_email(csrf_sesji, odbiorcy=puste))
        assert odp.status_code == 400, (puste, odp.text)
    assert liczba(ustawienia, "SELECT count(*) FROM kolejka_zadan") == 0


def test_email_nieznanej_faktury_to_404_bez_zadania(klient, csrf_sesji, ustawienia):
    assert klient.post("/faktury-sprzedaz/999/email", data=_email(csrf_sesji)).status_code == 404
    assert liczba(ustawienia, "SELECT count(*) FROM kolejka_zadan") == 0


# --- raport kasy (RO): ta sama funkcja co CLI i okno (reguła 4) ---


@pokrywa_mutacje("zapisz_raport_kasy")
@JDG
def test_raport_kasy_1230_zl_zapisuje_ro_k19_1000_k20_230_jeden_raz_na_token(
    klient, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna
):
    dane = {**_podstawa(csrf_sesji), "data_raportu": "2026-12-10", "brutto": "1230,00", "stawka": "23"}

    pierwszy = klient.post("/faktury-sprzedaz/raport-kasy", data=dane)
    drugi = klient.post("/faktury-sprzedaz/raport-kasy", data=dane)

    assert pierwszy.status_code == drugi.status_code == 200, pierwszy.text
    assert "RO/2026/0001" in pierwszy.text
    assert liczba(ustawienia, "SELECT count(*) FROM rejestr_vat_raport_kasy") == 1
    assert wiersz(ustawienia, "SELECT k_19, k_20 FROM rejestr_vat_raport_kasy") == ("1000.00", "230.00")


@JDG
def test_raport_kasy_bez_stawki_to_odmowa_i_brak_zapisu(klient, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna):
    dane = {**_podstawa(csrf_sesji), "data_raportu": "2026-12-10", "brutto": "1230,00", "stawka": ""}

    odp = klient.post("/faktury-sprzedaz/raport-kasy", data=dane)

    assert "Podaj stawkę" in odp.text
    assert liczba(ustawienia, "SELECT count(*) FROM rejestr_vat_raport_kasy") == 0


@JDG
def test_raport_kasy_poprawiony_formularz_tym_samym_tokenem_zapisuje_raport(
    klient, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna
):
    """C228#2: odmowa domeny przed zapisem zwalnia token, wiec poprawiony formularz tym samym tokenem sie wykonuje.
    Brutto 1230,00 przy 23 % to netto 1000,00 i VAT 230,00. Bez poprawki powtorka zwraca stara odmowe."""
    dane = {**_podstawa(csrf_sesji), "data_raportu": "2026-12-10", "brutto": "1230,00"}

    odmowa = klient.post("/faktury-sprzedaz/raport-kasy", data={**dane, "stawka": ""})
    assert "Podaj stawkę" in odmowa.text

    poprawka = klient.post("/faktury-sprzedaz/raport-kasy", data={**dane, "stawka": "23"})
    assert poprawka.status_code == 200, poprawka.text
    assert "RO/2026/0001" in poprawka.text
    assert liczba(ustawienia, "SELECT count(*) FROM rejestr_vat_raport_kasy") == 1
    assert wiersz(ustawienia, "SELECT k_19, k_20 FROM rejestr_vat_raport_kasy") == ("1000.00", "230.00")


def _ustaw_vat_czynny(baza_ksiegowa) -> None:
    """Profil JDG z czynnym VAT od 1.01.2026: RO zw wymaga statusu czynnego na dzień raportu."""
    with transakcja(baza_ksiegowa):
        podatki_profil.zapisz(
            baza_ksiegowa,
            obowiazuje_od=date(2026, 1, 1),
            forma_opodatkowania="liniowy",
            status_vat="czynny",
            czestotliwosc_jpk="miesieczna",
            metoda_kasowa=False,
            kod_urzedu_skarbowego="0202",
            nazwa_urzedu="Urząd Skarbowy Testowy",
            adres_urzedu="ul. Testowa 1, 00-001 Warszawa",
        )


@JDG
def test_raport_kasy_zw_zapisuje_k10_bez_podatku(klient, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna):
    """Stawka zw z formularza idzie do K_10 bez VAT: ta sama usługa co CLI i okno (reguła 4)."""
    _ustaw_vat_czynny(baza_ksiegowa)
    odp = klient.post(
        "/faktury-sprzedaz/raport-kasy",
        data={**_podstawa(csrf_sesji), "data_raportu": "2026-12-10", "brutto": "1000,00", "stawka": "zw"},
    )

    assert odp.status_code == 200, odp.text
    assert "RO/2026/0001" in odp.text
    assert wiersz(ustawienia, "SELECT stawka, netto, podatek, k_10, k_13 FROM rejestr_vat_raport_kasy") == (
        "zw",
        "1000.00",
        "0.00",
        "1000.00",
        None,
    )


@JDG
def test_raport_kasy_zw_bez_statusu_czynnego_to_odmowa_z_droga_przez_fakture(
    klient, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna
):
    """Firma ze statusem innym niż czynny nie zapisuje RO zw: licznik art. 113 nie czyta raportów kasy.
    Odmowa wskazuje fakturę zwolniony_113 jako drogę dla sprzedaży zwolnionej."""
    odp = klient.post(
        "/faktury-sprzedaz/raport-kasy",
        data={**_podstawa(csrf_sesji), "data_raportu": "2026-12-10", "brutto": "1000,00", "stawka": "zw"},
    )

    assert "wymaga statusu czynnego VAT na dzień 2026-12-10, a firma ma status niezarejestrowany" in odp.text
    assert "zwolniony_113" in odp.text
    assert liczba(ustawienia, "SELECT count(*) FROM rejestr_vat_raport_kasy") == 0


@JDG
def test_strona_raportu_kasy_oferuje_stawki_0_procent_i_zw(klient, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna):
    """Lista stawek na stronie ma 0 % (K_13) i zw (K_10); zw bez znaku %."""
    tekst = klient.get("/faktury-sprzedaz").text

    assert '<option value="0">0%</option>' in tekst
    assert '<option value="zw">zw</option>' in tekst


@pokrywa_mutacje("usun_raport_kasy")
@JDG
def test_usuniecie_raportu_kasy_zdejmuje_wiersz_i_zostawia_slad(
    klient, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna
):
    """Raport RO zapisany na stronie usuwa się po numerze wpisanym dwa razy. Skutek w bazie:
    wiersz znika, a dziennik zdarzeń ma ślad usunięcia z numerem i kwotami."""
    klient.post(
        "/faktury-sprzedaz/raport-kasy",
        data={**_podstawa(csrf_sesji), "data_raportu": "2026-12-10", "brutto": "1230,00", "stawka": "23"},
    )
    assert liczba(ustawienia, "SELECT count(*) FROM rejestr_vat_raport_kasy") == 1

    odp = klient.post(
        "/faktury-sprzedaz/raport-kasy/usun",
        data={**_podstawa(csrf_sesji), "numer": "RO/2026/0001", "potwierdzenie": "RO/2026/0001"},
    )

    assert odp.status_code == 200, odp.text
    assert "Usunięto raport RO/2026/0001" in odp.text
    assert liczba(ustawienia, "SELECT count(*) FROM rejestr_vat_raport_kasy") == 0
    assert liczba(ustawienia, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'usuniecie_raportu_kasy'") == 1


@pokrywa_mutacje("storno_raportu_kasy")
@JDG
def test_storno_raportu_kasy_wpisuje_ujemny_ro_w_miesiacu_raportu(
    klient, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna
):
    """RO 1230,00 zł brutto na 23 % (netto 1000,00, VAT 230,00) storno z 11.12.2026 to RO/2026/0002 z kwotami
    ze znakiem minus: K_19 −1000,00, K_20 −230,00, w miesiącu raportu (2026-12). Oryginał zostaje w rejestrze,
    a numer storna idzie z roku storna."""
    klient.post(
        "/faktury-sprzedaz/raport-kasy",
        data={**_podstawa(csrf_sesji), "data_raportu": "2026-12-10", "brutto": "1230,00", "stawka": "23"},
    )

    odp = klient.post(
        "/faktury-sprzedaz/raport-kasy/storno",
        data={**_podstawa(csrf_sesji), "numer": "RO/2026/0001", "data_storna": "2026-12-11", "potwierdzenie": "RO/2026/0001"},
    )

    assert odp.status_code == 200, odp.text
    assert "Storno RO/2026/0002" in odp.text
    assert liczba(ustawienia, "SELECT count(*) FROM rejestr_vat_raport_kasy") == 2
    assert wiersz(ustawienia, "SELECT k_19, k_20 FROM rejestr_vat_raport_kasy WHERE dowod_sprzedazy = 'RO/2026/0002'") == (
        "-1000.00",
        "-230.00",
    )


@JDG
def test_usuniecie_raportu_kasy_bez_zgodnego_potwierdzenia_to_odmowa(
    klient, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna
):
    klient.post(
        "/faktury-sprzedaz/raport-kasy",
        data={**_podstawa(csrf_sesji), "data_raportu": "2026-12-10", "brutto": "1230,00", "stawka": "23"},
    )

    odp = klient.post(
        "/faktury-sprzedaz/raport-kasy/usun",
        data={**_podstawa(csrf_sesji), "numer": "RO/2026/0001", "potwierdzenie": "RO/2026/0002"},
    )

    assert odp.status_code == 400
    assert liczba(ustawienia, "SELECT count(*) FROM rejestr_vat_raport_kasy") == 1


@JDG
def test_raport_kasy_drugi_raport_z_innymi_danymi_tym_samym_tokenem_sie_zapisuje(
    klient, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna
):
    """Ten sam formularz z tym samym tokenem: drugi raport z innymi danymi
    jest nowym zapisem, a nie wynikiem pierwszego. Ręcznie: 1230,00 zł brutto przy 23 % to 1000,00 netto i 230,00 VAT;
    615,00 zł brutto przy 23 % to 500,00 netto i 115,00 VAT. Bez skrótu danych drugi raport dostałby powtórkę pierwszego."""
    pierwszy = klient.post(
        "/faktury-sprzedaz/raport-kasy",
        data={**_podstawa(csrf_sesji), "data_raportu": "2026-12-10", "brutto": "1230,00", "stawka": "23"},
    )
    assert pierwszy.status_code == 200, pierwszy.text

    drugi = klient.post(
        "/faktury-sprzedaz/raport-kasy",
        data={
            **_podstawa(csrf_sesji),
            "data_raportu": "2026-12-11",
            "brutto": "615,00",
            "stawka": "23",
        },
    )
    assert drugi.status_code == 200, drugi.text
    assert "RO/2026/0002" in drugi.text
    assert "nic nie zapisano drugi raz" not in drugi.text
    assert wiersze(
        ustawienia, "SELECT k_19, k_20 FROM rejestr_vat_raport_kasy ORDER BY CAST(k_19 AS REAL)"
    ) == [("500.00", "115.00"), ("1000.00", "230.00")]
