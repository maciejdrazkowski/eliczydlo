"""Plik DRA w KEDU 5.7 na stronie.

`POST /podatki/dra-kedu` woła ten sam adapter co okno i CLI
(`zapisz_dra_kedu`), zapisuje plik w `20_BIEZACE/<rok>/zus/` i pokazuje
wydruk kontrolny z SHA-256; `POST /podatki/dra-kedu/pobierz` oddaje plik (409
przy innym SHA-256); `POST /podatki/dra-kedu/odnotuj` zapisuje złożenie w
rejestrze ze skrótem liczonym z pliku na dysku. PESEL płatnika jest zmyślony
(dane testowe ZUS) i nie może trafić na stronę, do `web.db` ani do logu.
"""

from __future__ import annotations

import hashlib
import logging
import re
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
from lxml import etree

from eliczydlo.klienci import polecenia
from eliczydlo.podatki import profil as podatki_profil
from eliczydlo.podatki import ubezpieczenie as podatki_ubezpieczenie
from tests.conftest import kontekst_testowy, oznacz_profil_vat
from tests.test_zus_kedu_platnika import _anna_zatwierdzona
from tests.dane_zgloszenia import SQL_DANE_OSOBY
from tests.web.mapa_pokrycia import pokrywa_mutacje
from tests.web.pomocnicze_miesiaca import TOKEN, tekst_strony, uruchom_cli

PESEL_TESTOWY = "44051401458"
OKRES = "2026-09"
OKRES_Z_OSOBA = "2026-12"
TOKEN_2 = "b" * 32


@pytest.fixture(autouse=True)
def _nazwa_skrocona_jdg(podmiot_web: Path) -> None:
    """II.p6 DRA właściciela bierze nazwę skróconą z `[zus]` (poradnik ZUS DRA). Bez niej DRA nie powstaje."""
    tekst = podmiot_web.read_bytes().decode("utf-8")
    if "nazwa_skrocona_platnika" not in tekst:
        tekst += '\n[zus]\nnazwa_skrocona_platnika = "Testowa JDG"\n'
    podmiot_web.write_bytes(tekst.encode("utf-8"))


@pytest.fixture(autouse=True)
def _data_urodzenia_z_peselu(podmiot_web: Path) -> None:
    """Data urodzenia zgodna z PESEL-em testowym (generator sprawdza je razem).
    Osobna nazwa zamiast nadpisania `podmiot_web`: drugie nadpisanie w module
    obok `test_web_podatki_pit36l_xml.py` psuje tam parametryzację fikstury."""
    tekst = podmiot_web.read_bytes().decode("utf-8")
    tekst, ile = re.subn(r'(?m)^data_urodzenia = "[^"]*"', 'data_urodzenia = "1944-05-14"', tekst)
    assert ile == 1
    podmiot_web.write_bytes(tekst.encode("utf-8"))


def _platnik(
    conn, *, kod_tytulu: str = "05 10 00", od: date = date(2026, 1, 1), zakres: tuple[str, ...] = ("zdrowotne",)
) -> None:
    """Okres od rozpoczęcia działalności z configu: składka zdrowotna liczy dochód narastająco od tego dnia,
    więc miesiąc bez tytułu ubezpieczenia odmawia."""
    oznacz_profil_vat(conn)
    uid = podatki_ubezpieczenie.zapisz_ubezpieczonego(
        conn, imie="Jan", nazwisko="Platnikowy", pesel=PESEL_TESTOWY, rola="wlasciciel"
    )
    podatki_ubezpieczenie.zapisz_okres(
        conn,
        ubezpieczony_id=uid,
        kod_tytulu=kod_tytulu,
        obowiazuje_od=od,
        obowiazuje_do=None,
        podstawa_zdrowotnej="dochod",
        zakres_skladek=zakres,
        podstawa_deklarowana=None,
    )
    podatki_ubezpieczenie.zapisz_podstawe_etatu(
        conn, ubezpieczony_id=uid, miesiac_od=od.strftime("%Y-%m"), miesiac_do=None, kwota=Decimal("5000.00")
    )
    conn.commit()


def _plik(cfg):
    return cfg.sciezka("biezace") / "2026" / "zus" / f"{OKRES}-dra-01-kedu.xml"


def _platnik_mzp(conn) -> None:
    """Właściciel na Małym ZUS Plus od 1.01.2025 z podstawą 2 465,76 zł i ulgą maly_zus_plus,
    profil liniowy od 1.01.2025 i rok 2026 zamknięty w KPiR (przychód 100 000,00 zł, dochód 60 000,00 zł)."""
    uid = podatki_ubezpieczenie.zapisz_ubezpieczonego(
        conn, imie="Jan", nazwisko="Platnikowy", pesel=PESEL_TESTOWY, rola="wlasciciel"
    )
    okres_id = podatki_ubezpieczenie.zapisz_okres(
        conn,
        ubezpieczony_id=uid,
        kod_tytulu="05 90 00",
        obowiazuje_od=date(2025, 1, 1),
        obowiazuje_do=None,
        podstawa_zdrowotnej="dochod",
        podstawa_deklarowana=None,
        zakres_skladek=("emerytalne", "rentowe", "chorobowe", "wypadkowe"),
    )
    # Podstawa Małego ZUS Plus jest na rok: DRA za styczeń 2027 czyta podstawę z 2027.
    for rok in (2026, 2027):
        podatki_ubezpieczenie.zapisz_podstawe_mzp(
            conn, ubezpieczony_id=uid, rok=rok, kwota=Decimal("2465.76")
        )
    podatki_ubezpieczenie.zapisz_ulge(
        conn,
        okres_ubezpieczenia_id=okres_id,
        rodzaj="maly_zus_plus",
        obowiazuje_od=date(2025, 1, 1),
        obowiazuje_do=None,
        podstawa_prawna="art. 18c ustawy o systemie ubezpieczeń społecznych",
    )
    podatki_profil.zapisz(
        conn,
        obowiazuje_od=date(2025, 1, 1),
        obowiazuje_do=None,
        forma_opodatkowania="liniowy",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="1435",
        nazwa_urzedu="US Warszawa-Śródmieście",
        adres_urzedu="ul. Marszałkowska 100/102, 00-017 Warszawa",
    )
    conn.execute(
        "INSERT INTO kpir_wpis (rok, lp, miesiac, data_zdarzenia, kol8_opis, zrodlo_typ,"
        " kol11_razem_przychod, kol16_razem_wydatki)"
        " VALUES (2026, 1, '2026-06', '2026-06-10', 'Wpis testowy', 'faktura_zakupu', '100000.00', '40000.00')"
    )
    conn.execute(
        "INSERT INTO zamkniecie_roku (rok, suma_kontrolna, dochod_roczny, "
        "remanent_poczatkowy, remanent_koncowy) VALUES (2026, 'test', '60000.00', '0.00', '0.00')"
    )
    conn.commit()


def _post(klient, csrf, sciezka, token=TOKEN, **pola):
    return klient.post(sciezka, data={"csrf": csrf, "token_operacji": token, **pola})


def _bez_danych_osobowych(tekst: str) -> None:
    assert PESEL_TESTOWY not in tekst and "Platnikowy" not in tekst


@pokrywa_mutacje("zapisz_dra_kedu")
def test_plik_dra_jest_taki_jak_z_cli_a_strona_pokazuje_wydruk_i_sha256_bez_peselu(
    klient, csrf_sesji, ustawienia, podmiot_web, baza_ksiegowa, capsys, web_db
):
    _platnik(baza_ksiegowa)
    przed = "\n".join(web_db.iterdump())

    odp = _post(klient, csrf_sesji, "/podatki/dra-kedu", okres=OKRES)

    assert odp.status_code == 200, odp.text
    plik = _plik(ustawienia.cfg)
    sha = hashlib.sha256(plik.read_bytes()).hexdigest()
    tekst = tekst_strony(odp)
    assert sha in tekst and str(plik) in tekst
    assert "05 10" in tekst and "Plik zapisany i zwalidowany schematem XSD KEDU 5.7" in tekst
    assert polecenia.ZDANIE_IMPORT_DRA_KEDU in tekst
    _bez_danych_osobowych(odp.text)
    po = "\n".join(web_db.iterdump())
    assert po == przed or (PESEL_TESTOWY not in po and "Platnikowy" not in po)

    # Ten sam plik co w wierszu poleceń.
    plik.unlink()
    kod, wyjscie = uruchom_cli(podmiot_web, capsys, "zus", "dra-kedu", "--okres", OKRES)
    assert kod == 0, wyjscie
    assert hashlib.sha256(plik.read_bytes()).hexdigest() == sha
    assert f"SHA-256: {sha}" in wyjscie


def test_pobranie_oddaje_plik_i_odmawia_przy_innym_sha256(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    _platnik(baza_ksiegowa)
    assert _post(klient, csrf_sesji, "/podatki/dra-kedu", okres=OKRES).status_code == 200
    plik = _plik(ustawienia.cfg)
    sha = hashlib.sha256(plik.read_bytes()).hexdigest()

    odp = _post(klient, csrf_sesji, "/podatki/dra-kedu/pobierz", okres=OKRES, sha256=sha)
    assert odp.status_code == 200
    assert "attachment" in odp.headers["content-disposition"]
    assert f"{OKRES}-dra-01-kedu.xml" in odp.headers["content-disposition"]
    assert odp.content == plik.read_bytes()

    _wpis_kpir_sierpien(baza_ksiegowa)
    bajty = plik.read_bytes()
    inny = _post(klient, csrf_sesji, "/podatki/dra-kedu/pobierz", okres=OKRES, sha256=sha)
    assert inny.status_code == 409
    assert "zmieniły się od podglądu" in tekst_strony(inny)
    assert inny.headers["content-type"].startswith("text/html")
    assert plik.read_bytes() == bajty


def _wpis_kpir_sierpien(conn) -> None:
    """Dochód miesiąca poprzedniego (sierpnia) dla DRA za wrzesień: zmiana danych po zapisie."""
    conn.execute(
        "INSERT INTO kpir_wpis (rok, lp, miesiac, data_zdarzenia, kol8_opis, zrodlo_typ,"
        " kol11_razem_przychod, kol16_razem_wydatki)"
        " VALUES (2026, 1, '2026-08', '2026-08-10', 'Wpis testowy', 'faktura_zakupu', '20000.00', '0')"
    )
    conn.commit()


def test_podglad_dra_ze_strony_bez_pliku(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    # Zapis, potem zmiana dochodu miesiąca poprzedniego: podgląd pokazuje inne kwoty, a katalog zus zostaje bajt
    # w bajt taki sam, bez pliku .nieaktualny.
    _platnik(baza_ksiegowa)
    assert _post(klient, csrf_sesji, "/podatki/dra-kedu", okres=OKRES).status_code == 200
    _wpis_kpir_sierpien(baza_ksiegowa)
    katalog = _plik(ustawienia.cfg).parent
    przed = {p.name: p.read_bytes() for p in katalog.iterdir()}

    odp = _post(klient, csrf_sesji, "/podatki/dra-kedu/podglad", okres=OKRES)

    assert odp.status_code == 200, odp.text
    assert "Podgląd: pliku jeszcze nie zapisano." in tekst_strony(odp)
    assert {p.name: p.read_bytes() for p in katalog.iterdir()} == przed
    assert not any(p.name.endswith(".nieaktualny") for p in katalog.iterdir())
    _bez_danych_osobowych(odp.text)


def test_jdg_z_osoba_podglad_i_zapis_ze_skrotem_przez_strone(
    klient, csrf_sesji, ustawienia, baza_ksiegowa, podmiot_web, capsys
):
    """Właściciel z osobą na etacie: podgląd pokazuje DRA płatnika, zapis z jego skrótem zapisuje te same bajty,
    zapis bez skrótu i zapis ze złym skrótem nie zostawiają pliku."""
    _platnik(baza_ksiegowa)
    if not podatki_profil.lista(baza_ksiegowa):
        podatki_profil.zapisz(
            baza_ksiegowa,
            obowiazuje_od=date(2025, 1, 1),
            obowiazuje_do=None,
            forma_opodatkowania="liniowy",
            status_vat="czynny",
            czestotliwosc_jpk="miesieczna",
            kod_urzedu_skarbowego="1435",
            nazwa_urzedu="US Warszawa-Śródmieście",
            adres_urzedu="ul. Marszałkowska 100/102, 00-017 Warszawa",
        )
    _anna_zatwierdzona(ustawienia.cfg, baza_ksiegowa, kontekst_testowy("DRA JDG z osobą: lista płac"))
    baza_ksiegowa.commit()
    plik_platnika = ustawienia.cfg.sciezka("biezace") / "2026" / "zus" / "2026-12-dra-platnika-kedu.xml"

    odp = _post(klient, csrf_sesji, "/podatki/dra-kedu/podglad", okres=OKRES_Z_OSOBA)

    assert odp.status_code == 200, odp.text
    assert not plik_platnika.exists()
    sha = re.search(r"SHA-256 podglądu</dt><dd><code>([0-9a-f]{64})", odp.text).group(1)

    zapis = _post(klient, csrf_sesji, "/podatki/dra-kedu", okres=OKRES_Z_OSOBA, sha256=sha)

    assert zapis.status_code == 200, zapis.text
    assert hashlib.sha256(plik_platnika.read_bytes()).hexdigest() == sha

    bez_skrotu = _post(klient, csrf_sesji, "/podatki/dra-kedu", okres=OKRES_Z_OSOBA)
    assert bez_skrotu.status_code == 409
    assert "Plik DRA nie powstał" in tekst_strony(bez_skrotu)
    assert hashlib.sha256(plik_platnika.read_bytes()).hexdigest() == sha

    kod, wyjscie = uruchom_cli(
        podmiot_web, capsys, "zus", "dra-kedu", "--okres", OKRES_Z_OSOBA, "--oczekiwany-sha256", "0" * 64
    )
    assert kod == 1 and "zmieniły się od podglądu" in wyjscie
    assert hashlib.sha256(plik_platnika.read_bytes()).hexdigest() == sha


def test_odmowa_innego_kodu_tytulu_to_409_bez_pliku_i_bez_danych_osobowych(
    klient, csrf_sesji, ustawienia, baza_ksiegowa, web_db, caplog
):
    _platnik(baza_ksiegowa, kod_tytulu="05 70 00")
    przed = "\n".join(web_db.iterdump())

    with caplog.at_level(logging.DEBUG):
        odp = _post(klient, csrf_sesji, "/podatki/dra-kedu", okres=OKRES)

    assert odp.status_code == 409
    tekst = tekst_strony(odp)
    assert "Plik DRA nie powstał" in tekst and "05 70 00" in tekst
    assert "nie ma zapisanej ulgi" in tekst
    assert polecenia.ZDANIE_IMPORT_DRA_KEDU in tekst
    assert "Pobierz plik KEDU" not in tekst and "Odnotuj złożenie DRA" not in tekst
    assert not _plik(ustawienia.cfg).exists()
    _bez_danych_osobowych(odp.text)
    _bez_danych_osobowych(caplog.text)
    assert "\n".join(web_db.iterdump()) == przed


def test_brak_platnika_to_409_z_powodem(klient, csrf_sesji, ustawienia):
    odp = _post(klient, csrf_sesji, "/podatki/dra-kedu", okres=OKRES)

    assert odp.status_code == 409
    assert "Plik DRA nie powstał" in tekst_strony(odp)
    assert not _plik(ustawienia.cfg).exists()


@pokrywa_mutacje("odnotuj_zlozenie_dra_kedu")
def test_zly_sha256_zwalnia_token_i_poprawny_wpis_sie_zapisuje(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    _platnik(baza_ksiegowa)
    assert _post(klient, csrf_sesji, "/podatki/dra-kedu", okres=OKRES).status_code == 200
    sha = hashlib.sha256(_plik(ustawienia.cfg).read_bytes()).hexdigest()
    pola = {"okres": OKRES, "zlozono": "2026-10-15", "identyfikator": "ePlatnik-1"}

    odmowa = _post(klient, csrf_sesji, "/podatki/dra-kedu/odnotuj", token=TOKEN_2, sha256="0" * 64, **pola)
    assert "Wpis nie powstał" in odmowa.text, odmowa.text
    assert baza_ksiegowa.execute("SELECT count(*) FROM zlozenie").fetchone() == (0,)

    odp = _post(klient, csrf_sesji, "/podatki/dra-kedu/odnotuj", token=TOKEN_2, sha256=sha, **pola)
    assert "Odnotowano złożenie ZUS DRA" in tekst_strony(odp), odp.text
    assert baza_ksiegowa.execute("SELECT count(*) FROM zlozenie").fetchone() == (1,)


@pokrywa_mutacje("odnotuj_zlozenie_dra_kedu")
def test_odnotowanie_zapisuje_wpis_z_sha256_pliku_raz_na_token(
    klient, csrf_sesji, ustawienia, baza_ksiegowa, web_db
):
    _platnik(baza_ksiegowa)
    assert _post(klient, csrf_sesji, "/podatki/dra-kedu", okres=OKRES).status_code == 200
    sha = hashlib.sha256(_plik(ustawienia.cfg).read_bytes()).hexdigest()
    pola = {"okres": OKRES, "sha256": sha, "zlozono": "2026-10-15", "identyfikator": "ePlatnik-1"}

    odp = _post(klient, csrf_sesji, "/podatki/dra-kedu/odnotuj", token=TOKEN_2, **pola)
    powtorka = _post(klient, csrf_sesji, "/podatki/dra-kedu/odnotuj", token=TOKEN_2, **pola)

    assert odp.status_code == 200, odp.text
    assert "Odnotowano złożenie ZUS DRA za 2026-09" in tekst_strony(odp)
    assert powtorka.status_code == 200
    wiersze = baza_ksiegowa.execute(
        "SELECT kanal, rodzaj, okres, zrodlo, sha256_pliku, identyfikator FROM zlozenie"
    ).fetchall()
    assert [tuple(w) for w in wiersze] == [("zus_dra", "ZUS DRA", OKRES, "recznie", sha, "ePlatnik-1")]
    zrzut = "\n".join(web_db.iterdump())
    assert PESEL_TESTOWY not in zrzut and "Platnikowy" not in zrzut


def test_odnotowanie_pliku_zmienionego_po_wydruku_to_odmowa_bez_wpisu(
    klient, csrf_sesji, ustawienia, baza_ksiegowa
):
    _platnik(baza_ksiegowa)
    assert _post(klient, csrf_sesji, "/podatki/dra-kedu", okres=OKRES).status_code == 200

    odp = _post(
        klient, csrf_sesji, "/podatki/dra-kedu/odnotuj", token=TOKEN_2, okres=OKRES, sha256="1" * 64, zlozono="2026-10-15"
    )

    assert "inny SHA-256" in tekst_strony(odp) and "Wpis nie powstał" in tekst_strony(odp)
    assert baza_ksiegowa.execute("SELECT COUNT(*) FROM zlozenie").fetchone()[0] == 0


def test_zle_wejscie_i_tylko_post(klient, csrf_sesji):
    assert _post(klient, csrf_sesji, "/podatki/dra-kedu", okres="").status_code == 400
    assert _post(klient, csrf_sesji, "/podatki/dra-kedu", okres="2026-13").status_code == 400
    assert _post(klient, csrf_sesji, "/podatki/dra-kedu", okres="../x").status_code == 400
    assert _post(klient, csrf_sesji, "/podatki/dra-kedu", token="krotki", okres=OKRES).status_code == 400
    assert _post(klient, csrf_sesji, "/podatki/dra-kedu/pobierz", okres=OKRES, sha256="abc").status_code == 400
    assert (
        _post(klient, csrf_sesji, "/podatki/dra-kedu/odnotuj", okres=OKRES, sha256="0" * 64, zlozono="").status_code
        == 400
    )
    assert klient.get("/podatki/dra-kedu").status_code == 405


def test_bez_csrf_odmowa(klient, csrf_sesji):
    odp = klient.post("/podatki/dra-kedu", data={"token_operacji": TOKEN, "okres": OKRES})
    assert odp.status_code in (400, 403)


@pytest.mark.parametrize("karta", ["skladka"])
def test_przycisk_jest_na_ekranie_podatki_w_karcie_skladki(klient, csrf_sesji, karta):
    odp = klient.get(f"/podatki?okres={OKRES}&rok=2026&karta={karta}")

    assert odp.status_code == 200
    assert 'action="/podatki/dra-kedu/podglad"' in odp.text
    assert f"Pokaż DRA za {OKRES}" in tekst_strony(odp)
    assert polecenia.ZDANIE_IMPORT_DRA_KEDU in tekst_strony(odp)


def test_plik_dra_za_styczen_mzp_zawiera_zusdra2_jak_z_cli(
    klient, csrf_sesji, ustawienia, podmiot_web, baza_ksiegowa, capsys
):
    _platnik_mzp(baza_ksiegowa)
    plik = ustawienia.cfg.sciezka("biezace") / "2027" / "zus" / "2027-01-dra-01-kedu.xml"

    odp = _post(klient, csrf_sesji, "/podatki/dra-kedu", okres="2027-01")

    assert odp.status_code == 200, odp.text
    tekst = tekst_strony(odp)
    assert "DRA cz. II (ZUSDRA2, art. 18c ust. 9 pkt 2): przychód za 2026 100000.00 zł" in tekst
    korzen = etree.fromstring(plik.read_bytes())
    ns = {"k": "http://www.zus.pl/2026/KEDU_5_7"}
    assert korzen.xpath("/k:KEDU/k:ZUSDRA2/k:III/k:p2/text()", namespaces=ns) == ["2465.76"]
    assert korzen.xpath("/k:KEDU/k:ZUSDRA2/k:IV/k:p6/text()", namespaces=ns) == ["60000.00"]
    _bez_danych_osobowych(odp.text)
    sha = hashlib.sha256(plik.read_bytes()).hexdigest()

    plik.unlink()
    kod, wyjscie = uruchom_cli(podmiot_web, capsys, "zus", "dra-kedu", "--okres", "2027-01")
    assert kod == 0, wyjscie
    assert hashlib.sha256(plik.read_bytes()).hexdigest() == sha


# --- odmowy ---


def test_dra_juz_zlozona_z_innym_plikiem_to_409_a_plik_zostaje(
    klient, csrf_sesji, ustawienia, baza_ksiegowa
):
    from eliczydlo.uslugi import zlozenia as uslugi_zlozenia
    from tests.conftest import kontekst_testowy

    _platnik(baza_ksiegowa)
    uslugi_zlozenia.odnotuj(
        baza_ksiegowa,
        kontekst=kontekst_testowy(),
        kanal="zus_dra",
        rodzaj="ZUS DRA",
        okres=OKRES,
        zlozono="2026-10-15",
        sha256_pliku="0" * 64,
    )

    odp = _post(klient, csrf_sesji, "/podatki/dra-kedu", okres=OKRES)

    assert odp.status_code == 409
    tekst = tekst_strony(odp)
    assert "Plik DRA nie powstał" in tekst and "już złożona" in tekst
    assert "Pobierz plik KEDU" not in tekst
    _bez_danych_osobowych(odp.text)


def test_zly_pesel_platnika_to_409_bez_wartosci_peselu(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    zly = "44051401459"  # PESEL testowy z zepsutą cyfrą kontrolną
    # Zapis odmawia PESEL-a z błędną cyfrą kontrolną, więc osobę zapisujemy poprawną, a zły numer wpisujemy
    # wprost, bo test sprawdza odmowę DRA, nie zapis.
    uid = podatki_ubezpieczenie.zapisz_ubezpieczonego(
        baza_ksiegowa, imie="Jan", nazwisko="Platnikowy", pesel="44051401458", rola="wlasciciel"
    )
    baza_ksiegowa.execute("UPDATE ubezpieczony SET pesel = ? WHERE id = ?", (zly, uid))
    podatki_ubezpieczenie.zapisz_okres(
        baza_ksiegowa,
        ubezpieczony_id=uid,
        kod_tytulu="05 10 00",
        obowiazuje_od=date(2026, 7, 14),
        obowiazuje_do=None,
        podstawa_zdrowotnej="dochod",
        zakres_skladek=("zdrowotne",),
        podstawa_deklarowana=None,
    )
    podatki_ubezpieczenie.zapisz_podstawe_etatu(
        baza_ksiegowa, ubezpieczony_id=uid, miesiac_od="2026-07", miesiac_do=None,
        kwota=Decimal("5000.00"),
    )
    baza_ksiegowa.commit()

    odp = _post(klient, csrf_sesji, "/podatki/dra-kedu", okres=OKRES)

    assert odp.status_code == 409
    assert "Plik DRA nie powstał" in tekst_strony(odp) and "PESEL" in tekst_strony(odp)
    assert zly not in odp.text
    assert not _plik(ustawienia.cfg).exists()


# --- korekta DRA: numer 02 i dalej ---


def _plik_numer(cfg, numer: int) -> Path:
    return cfg.sciezka("biezace") / "2026" / "zus" / f"{OKRES}-dra-{numer:02d}-kedu.xml"


def test_korekta_bez_zlozonej_deklaracji_to_409_bez_pliku(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    _platnik(baza_ksiegowa)

    odp = _post(klient, csrf_sesji, "/podatki/dra-kedu", okres=OKRES, korekta="1")

    assert odp.status_code == 409
    tekst = tekst_strony(odp)
    assert "nie jest złożona" in tekst and "nr 01" in tekst
    assert not _plik_numer(ustawienia.cfg, 2).exists()


def test_korekta_zlozonej_dra_numer_02_i_zmiana_bez_korekty_odmowa(
    podmiot_web, baza_ksiegowa, ustawienia, capsys
):
    from eliczydlo.uslugi import zlozenia as uslugi_zlozenia
    from eliczydlo.zus import kedu

    _platnik(baza_ksiegowa)
    kod, wyjscie = uruchom_cli(podmiot_web, capsys, "zus", "dra-kedu", "--okres", OKRES)
    assert kod == 0, wyjscie
    # Program czyta datę wypełnienia (XIII p1) tylko z pliku na dysku, którego SHA-256 jest w rejestrze, więc złożona
    # kopia pierwszej deklaracji zostaje na dysku pod numerem 01. Ma dopisany komentarz po korzeniu: skrót zgodny z tym,
    # co złożono, nie z dzisiejszym wygenerowaniem, czyli dane zmieniły się po złożeniu.
    zlozona = _plik_numer(ustawienia.cfg, 1)
    zlozona.write_bytes(zlozona.read_bytes() + b"<!-- kopia zlozona -->")
    kod, wyjscie = uruchom_cli(
        podmiot_web, capsys, "zlozenia", "dodaj", "--kanal", "zus_dra", "--rodzaj", "ZUS DRA",
        "--okres", OKRES, "--zlozono", "2026-10-15", "--plik-zlozony", str(zlozona),
    )
    assert kod == 0, wyjscie

    kod, wyjscie = uruchom_cli(podmiot_web, capsys, "zus", "dra-kedu", "--okres", OKRES)
    assert kod == 1 and "--korekta" in wyjscie and "już złożona" in wyjscie
    assert not _plik_numer(ustawienia.cfg, 2).exists()

    kod, wyjscie = uruchom_cli(podmiot_web, capsys, "zus", "dra-kedu", "--okres", OKRES, "--korekta")
    assert kod == 0, wyjscie
    assert "ZUS DRA 02 za" in wyjscie and "korekta" in wyjscie
    plik02 = _plik_numer(ustawienia.cfg, 2)
    assert plik02.is_file()
    assert kedu.numer_deklaracji_z_xml(plik02.read_bytes()) == 2

    kod, wyjscie = uruchom_cli(
        podmiot_web, capsys, "zlozenia", "dodaj", "--kanal", "zus_dra", "--rodzaj", "ZUS DRA",
        "--okres", OKRES, "--zlozono", "2026-11-20", "--plik-zlozony", str(plik02),
    )
    assert kod == 0, wyjscie
    baza_ksiegowa.commit()
    numery = sorted(
        z.numer_dokumentu for z in uslugi_zlozenia.lista(baza_ksiegowa, kanal="zus_dra", okres=OKRES)
    )
    assert numery == [1, 2]

    # Dane jak w złożonej korekcie: kolejny numer byłby pustą korektą, więc odmowa, bez pliku 03.
    kod, wyjscie = uruchom_cli(podmiot_web, capsys, "zus", "dra-kedu", "--okres", OKRES, "--korekta")
    assert kod == 1 and "nie zmieniły się" in wyjscie and "nr 02" in wyjscie
    assert not _plik_numer(ustawienia.cfg, 3).exists()


# --- zgłoszenia ZUS z kartoteki (ZUA, ZWUA) jako pliki KEDU w dane/eksport ---


def test_zgloszenie_zua_wlasciciela_z_okresu_i_termin_7_dni(podmiot_web, baza_ksiegowa, ustawienia, capsys):
    # Właściciel ze składkami społecznymi zgłasza się ZUA; sama zdrowotna dałaby ZZA.
    _platnik(baza_ksiegowa, od=date(2026, 7, 14), zakres=("emerytalne", "rentowe", "wypadkowe", "zdrowotne"))
    baza_ksiegowa.execute(SQL_DANE_OSOBY)
    baza_ksiegowa.commit()

    kod, wyjscie = uruchom_cli(podmiot_web, capsys, "zus", "zgloszenie", "--rodzaj", "ZUA")

    assert kod == 0, wyjscie
    # Okres od 14.07.2026: termin 7 dni bez przesunięcia na dzień roboczy (21.07.2026 to wtorek).
    assert "ZUA (KEDU 5.7)" in wyjscie and "kod tytułu 05 10 00" in wyjscie
    assert "termin zgłoszenia: 2026-07-21" in wyjscie
    plik = ustawienia.cfg.sciezka("eksport") / "ZUA-wlasciciel-2026-07-14-051000.xml"
    assert plik.is_file() and f"SHA-256: {hashlib.sha256(plik.read_bytes()).hexdigest()}" in wyjscie
    _bez_danych_osobowych(wyjscie)


def test_wyrejestrowanie_zwua_bez_daty_konca_to_odmowa(podmiot_web, baza_ksiegowa, ustawienia, capsys):
    _platnik(baza_ksiegowa)

    kod, wyjscie = uruchom_cli(podmiot_web, capsys, "zus", "wyrejestrowanie", "--przyczyna", "100")

    assert kod == 1 and "nie ma daty końca" in wyjscie and "Plik ZWUA NIE powstał" in wyjscie
    assert not any(ustawienia.cfg.sciezka("eksport").glob("ZWUA-*"))


def test_wyrejestrowanie_zwua_z_ostatniego_dnia_tytulu_i_termin(podmiot_web, baza_ksiegowa, ustawienia, capsys):
    _platnik(baza_ksiegowa)
    baza_ksiegowa.execute("UPDATE okres_ubezpieczenia SET obowiazuje_do = '2026-12-31'")
    baza_ksiegowa.commit()

    kod, wyjscie = uruchom_cli(podmiot_web, capsys, "zus", "wyrejestrowanie", "--przyczyna", "100")

    # Wyrejestrowanie z 1.01.2027; ostatni dzień tytułu 31.12.2026 plus 7 dni.
    assert kod == 0, wyjscie
    assert "data: 2027-01-01" in wyjscie and "termin zgłoszenia: 2027-01-07" in wyjscie
    assert (ustawienia.cfg.sciezka("eksport") / "ZWUA-wlasciciel-2027-01-01-051000.xml").is_file()


def test_zgloszenie_platnika_zpa_odmawia_wskazaniem_nip8(podmiot_web, capsys):
    kod, wyjscie = uruchom_cli(podmiot_web, capsys, "zus", "zgloszenie-platnika")

    assert kod == 1 and "NIP-8" in wyjscie and "Plik ZPA NIE powstał" in wyjscie


def test_data_zlozenia_na_wydruku_jest_pusta_i_wymagana(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    """Pole „Data złożenia” nie ma podstawionej dzisiejszej daty: dzień złożenia w ePłatniku wpisuje człowiek.
    Ręcznie: w tagu pola `zlozono` nie ma atrybutu `value`, a pole jest `required`."""
    _platnik(baza_ksiegowa)
    odp = _post(klient, csrf_sesji, "/podatki/dra-kedu", okres=OKRES)
    assert odp.status_code == 200, odp.text
    tag = odp.text[odp.text.index('<input type="date" name="zlozono"'):]
    tag = tag[: tag.index(">") + 1]
    assert "value=" not in tag and "required" in tag, tag
