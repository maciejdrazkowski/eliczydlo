"""Rezydencja odbiorcy wypłat i IFT: kartoteka, odmowy, pozycje skrzynki, zestawienie.

Liczby policzone ręcznie z przepisów. Dywidenda 10 000 zł, PIT 19 % = 1 900 zł (art. 30a ust. 1 pkt 4 PIT).
IFT-1R za 2026 r. do końca lutego 2027 r.; 28.02.2027 r. to niedziela, więc termin przypada 1.03.2027 r.
(art. 12 § 5 Ordynacji podatkowej, zgodnie z terminarzem programu). Osoba prawna: IFT-2R do 31.03.2027 r.
(art. 26 ust. 3 pkt 2 i ust. 3a CIT). Wypłata z dzieła 3 000 zł dla osoby z CZ: ryłtzałt 20 % = 600 zł (art. 29 ust. 1 pkt 1 PIT).
Odsetki od pożyczki 1 000 zł: 19 % = 190 zł (art. 30a ust. 1 pkt 1 PIT).

Test na bazie spółki z fikstury `dwa_podmioty_jdg_i_spolka`, odmowa dla JDG na jej bazie.
"""

from __future__ import annotations

import sqlite3
from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.klienci import polecenia
from eliczydlo.ksiegi import model as ksiegi_model
from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.place import pit11 as place_pit11
from eliczydlo.place import pit8ar as place_pit8ar
from eliczydlo.uslugi import dywidenda as uslugi_dywidenda
from eliczydlo.uslugi import ift as uslugi_ift
from eliczydlo.uslugi import place as uslugi_place
from eliczydlo.uslugi import rezydencja as uslugi_rezydencja
from eliczydlo.uslugi import skrzynka as uslugi_skrzynka
from eliczydlo.uslugi import zlozenia as uslugi_zlozenia
from tests.conftest import NIP_TESTOWY, NIP_TESTOWY_SPOLKA, kontekst_testowy


@pytest.fixture
def spolka(dwa_podmioty_jdg_i_spolka):
    """Spółka z rokiem kalendarzowym 2026 jako jedynym okresem obrotowym (IFT-2R liczy się po okresie)."""
    wynik = dwa_podmioty_jdg_i_spolka.spolka
    cfg = core_config.wczytaj(sciezka_config=wynik.plik_config)
    conn = db.polacz(wynik.sciezka_bazy)
    conn.row_factory = sqlite3.Row
    ksiegi_model.otworz_okres(conn, nazwa="2026", data_od=date(2026, 1, 1), data_do=date(2026, 12, 31))
    yield cfg, conn
    conn.close()


@pytest.fixture
def spolka_rok_obrotowy_lipiec(dwa_podmioty_jdg_i_spolka):
    """Spółka z rokiem obrotowym 01.07.2026–30.06.2027 zamiast roku kalendarzowego."""
    wynik = dwa_podmioty_jdg_i_spolka.spolka
    cfg = core_config.wczytaj(sciezka_config=wynik.plik_config)
    conn = db.polacz(wynik.sciezka_bazy)
    conn.row_factory = sqlite3.Row
    ksiegi_model.otworz_okres(conn, nazwa="2026/2027", data_od=date(2026, 7, 1), data_do=date(2027, 6, 30))
    yield cfg, conn
    conn.close()


@pytest.fixture
def jdg(dwa_podmioty_jdg_i_spolka):
    wynik = dwa_podmioty_jdg_i_spolka.jdg
    cfg = core_config.wczytaj(sciezka_config=wynik.plik_config)
    conn = db.polacz(wynik.sciezka_bazy)
    conn.row_factory = sqlite3.Row
    yield cfg, conn
    conn.close()


def _ustaw(cfg, conn, **zmiany):
    dane = dict(
        odbiorca="Wspólnik Niemiec",
        osoba="fizyczna",
        kraj="DE",
        cert_data=None,
        cert_wazny_do=None,
    )
    dane.update(zmiany)
    return uslugi_rezydencja.ustaw(
        cfg, conn, kontekst=kontekst_testowy("rezydencja", nip=NIP_TESTOWY_SPOLKA), **dane
    )


def _dywidenda(cfg, conn, **zmiany):
    """Dywidenda za 2025 r., uchwalona 30.06.2026 r., wypłacona 15.07.2026 r.: podatek 19 % od 10 000 zł."""
    dane = dict(
        kontekst=kontekst_testowy("dywidenda", nip=NIP_TESTOWY_SPOLKA),
        rodzaj="dywidenda",
        wspolnik="Wspólnik Niemiec",
        rok_obrotowy=2025,
        uchwala=date(2026, 6, 30),
        dzien_dywidendy=date(2026, 7, 1),
        kwota=Decimal("10000"),
        data_wyplaty=date(2026, 7, 15),
    )
    dane.update(zmiany)
    return uslugi_dywidenda.zapisz_dywidende(cfg, conn, **dane)


def _wiersz_osoby_prawnej_sprzed_odmowy(
    conn, *, data_wyplaty, kwota_zl, rok_obrotowy=2025, uchwala=date(2026, 6, 30), dzien_dywidendy=date(2026, 7, 1)
):
    """Wiersz dywidendy spółki z DE w bazie, tak jak zapisał go program przed odmową dla osoby prawnej (art. 22 CIT).
    Program takiego wpisu już nie tworzy; te testy sprawdzają tylko, jak IFT-2R czyta wiersz. Podatek 19 % z kwoty,
    domyślnie uchwała 30.06.2026 r., dzień dywidendy 1.07.2026 r., termin 20. dnia następnego miesiąca."""
    termin = date(data_wyplaty.year + (data_wyplaty.month == 12), data_wyplaty.month % 12 + 1, 20)
    conn.execute(
        "INSERT INTO dywidenda (rodzaj, rok_obrotowy, wspolnik, uchwala_data, dzien_dywidendy, kwota_grosze, "
        "data_wyplaty, pit_grosze, termin_wplaty, pomniejszenie_grosze, rezydencja_osoba, rezydencja_kraj) "
        "VALUES ('dywidenda', ?, 'Spółka Niemiecka', ?, ?, ?, ?, ?, ?, 0, 'prawna', 'DE')",
        (
            rok_obrotowy,
            uchwala.isoformat(),
            dzien_dywidendy.isoformat(),
            kwota_zl * 100,
            data_wyplaty.isoformat(),
            kwota_zl * 19,
            termin.isoformat(),
        ),
    )


DZIEN_ZESTAWIENIA = date(2027, 2, 10)
#: Fikcyjny PESEL o poprawnej sumie kontrolnej (03231500011).
PESEL_TESTOWY = "03231500011"


def test_migracja_0241_odrzuca_zle_dane_w_bazie(spolka):
    _cfg, conn = spolka
    zle = [
        ("firma", "DE", None, None),
        ("fizyczna", "de1", None, None),
        ("fizyczna", "PL", "2026-01-10", "2027-01-09"),
        ("fizyczna", "DE", "2026-01-10", None),
        ("fizyczna", "DE", "2026-05-01", "2026-04-01"),
    ]
    for numer, (osoba, kraj, cert_data, cert_wazny_do) in enumerate(zle):
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO rezydencja_odbiorcy (odbiorca, osoba, kraj, cert_data, cert_wazny_do) "
                "VALUES (?, ?, ?, ?, ?)",
                (f"Odbiorca {numer}", osoba, kraj, cert_data, cert_wazny_do),
            )


def test_migracja_0241_daje_starym_pozycjom_podstawe_rezydenta(tmp_path):
    """Pozycje sprzed 0241 (zatwierdzone i robocze) policzono jak dla rezydenta. Bez podstawy wypadłyby z PIT-11
    i PIT-8AR, a PIT-4R by odmawiał."""
    conn = sqlite3.connect(tmp_path / "stara.db")
    for plik in sorted(db.MIGRACJE_DIR.glob("*.sql")):
        if plik.name < "0241":
            conn.executescript(plik.read_text(encoding="utf-8"))
    conn.execute("PRAGMA foreign_keys = OFF")
    wymagane = [
        w[1] for w in conn.execute("PRAGMA table_info(pozycja_listy_plac)") if w[3] and w[4] is None and not w[5]
    ]
    for umowa in (1, 2):
        wartosci = [umowa if k == "umowa_placowa_id" else 1 if k == "lista_plac_id" else "0" for k in wymagane]
        conn.execute(
            f"INSERT INTO pozycja_listy_plac ({', '.join(wymagane)}) VALUES ({', '.join('?' * len(wymagane))})",
            wartosci,
        )
    conn.commit()

    conn.executescript((db.MIGRACJE_DIR / "0241_rezydencja_odbiorcy.sql").read_text(encoding="utf-8"))

    assert conn.execute("SELECT podstawa_zaliczki FROM pozycja_listy_plac").fetchall() == [("rezydent",)] * 2
    conn.close()


def test_ustaw_odmawia_przed_zapisem(spolka):
    cfg, conn = spolka
    przypadki = [
        dict(osoba="firma"),
        dict(kraj=""),
        dict(kraj="XX"),
        dict(cert_data=date(2026, 1, 10)),
        dict(kraj="PL", cert_data=date(2026, 1, 10), cert_wazny_do=date(2027, 1, 9)),
        dict(cert_data=date(2026, 5, 1), cert_wazny_do=date(2026, 4, 1)),
        dict(odbiorca="   "),
    ]
    for zmiany in przypadki:
        with pytest.raises(NieprawidloweDaneError):
            _ustaw(cfg, conn, **zmiany)
    assert conn.execute("SELECT count(*) FROM rezydencja_odbiorcy").fetchone()[0] == 0


def test_ustaw_zapisuje_kraj_wielkimi_literami_i_zmienia_wiersz(spolka):
    cfg, conn = spolka
    wiersz = _ustaw(cfg, conn, odbiorca="  Wspólnik Niemiec ", kraj="de", cert_data=date(2026, 1, 10),
                    cert_wazny_do=date(2027, 1, 9))
    assert (wiersz.odbiorca, wiersz.kraj, wiersz.osoba) == ("Wspólnik Niemiec", "DE", "fizyczna")
    _ustaw(cfg, conn, osoba="prawna", kraj="NL")
    wiersze = conn.execute("SELECT odbiorca, osoba, kraj, cert_data FROM rezydencja_odbiorcy").fetchall()
    assert [tuple(w) for w in wiersze] == [("Wspólnik Niemiec", "prawna", "NL", None)]
    dziennik = conn.execute(
        "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'rezydencja_odbiorcy_ustaw'"
    ).fetchone()[0]
    assert dziennik == 2


def test_jdg_odmawia_rezydencji(dwa_podmioty_jdg_i_spolka):
    wynik = dwa_podmioty_jdg_i_spolka.jdg
    cfg = core_config.wczytaj(sciezka_config=wynik.plik_config)
    conn = db.polacz(wynik.sciezka_bazy)
    try:
        with pytest.raises(NieprawidloweDaneError):
            _ustaw(cfg, conn)
        assert conn.execute("SELECT count(*) FROM rezydencja_odbiorcy").fetchone()[0] == 0
    finally:
        conn.close()


def _wyplac_z_listy_jdg(cfg, conn, umowa_id: int, brutto: str) -> None:
    """Zatwierdzona lista JDG za czerwiec 2026 r., wypłata 10.06.2026 r. (ten sam przebieg co `_wyplac_z_listy`)."""
    lista_id = uslugi_place.utworz_liste_plac(
        cfg,
        conn,
        kontekst=kontekst_testowy("lista", nip=NIP_TESTOWY),
        miesiac_tekst="2026-06",
        data_wyplaty_tekst="2026-06-10",
        numer_tekst="6/2026",
    )
    uslugi_place.dodaj_pozycje_listy_plac(
        cfg,
        conn,
        kontekst=kontekst_testowy("pozycja", nip=NIP_TESTOWY),
        lista_id=lista_id,
        umowa_id=umowa_id,
        brutto_tekst=brutto,
    )
    uslugi_place.zatwierdz_liste_plac(
        cfg,
        conn,
        kontekst=kontekst_testowy("zatwierdzenie", nip=NIP_TESTOWY),
        lista_id=lista_id,
        dzisiaj=date(2026, 6, 10),
    )


def test_jdg_bez_numeru_osoby_odmawia_z_podaniem_ubezpieczony(jdg):
    """JDG nie ma wspólników, więc wpis po samej nazwie odmawia. Komunikat ma wskazać `--ubezpieczony`, a nie ekran
    dywidend: rezydencję osoby z umowy zapisuje się z jej numerem (test niżej). Przed zmianą odmowa mówiła o dywidendzie."""
    cfg, conn = jdg
    with pytest.raises(NieprawidloweDaneError, match="--ubezpieczony") as blad:
        _ustaw(cfg, conn)
    assert blad.value.kod == "rezydencja.ubezpieczony_wymagany"
    assert conn.execute("SELECT count(*) FROM rezydencja_odbiorcy").fetchone()[0] == 0


def test_jdg_wpisuje_rezydencje_osoby_z_umowy_i_daje_ift1r(jdg):
    """JDG nie ma wspólników, więc dywidendy i odsetki jej nie dotyczą, ale dzieło dla osoby z CZ tak. Rezydencję
    wpisuje się przy osobie z kartoteki płacowej. Dzieło 3 000 zł: ryczałt 20 % = 600 zł (art. 29 ust. 1 pkt 1 PIT).
    Płatnik JDG z art. 41 ust. 4 PIT wykazuje to w IFT-1R (art. 42 ust. 2 pkt 2 PIT)."""
    cfg, conn = jdg
    umowa_id = _umowa_dzielo(cfg, conn, nip=NIP_TESTOWY)
    osoba = _osoba_umowy(conn, umowa_id)
    uslugi_rezydencja.ustaw(
        cfg,
        conn,
        kontekst=kontekst_testowy("rezydencja", nip=NIP_TESTOWY),
        odbiorca="Ludmila Testova",
        osoba="fizyczna",
        kraj="CZ",
        ubezpieczony_id=osoba,
    )
    _wyplac_z_listy_jdg(cfg, conn, umowa_id, "3000.00")

    zestawienie = uslugi_ift.zestawienie(cfg, conn, 2026)
    assert [(w.wspolnik, w.rodzaj, str(w.kwota), str(w.pit)) for w in zestawienie.ift1r] == [
        ("Ludmila Testova", "dzielo", "3000", "600")
    ]
    assert [r.odbiorca for r in uslugi_rezydencja.lista(conn)] == ["Ludmila Testova"]
    pozycje = uslugi_skrzynka._pozycje_ift1r(cfg, conn, DZIEN_ZESTAWIENIA)
    assert [p.identyfikator for p in pozycje] == ["placowe:ift1r:2026:nierezydent"]


def test_przypadek_1_dywidenda_nierezydent_osoba_fizyczna_daje_ift1r(spolka):
    cfg, conn = spolka
    _ustaw(cfg, conn)
    _dywidenda(cfg, conn)

    pozycje = uslugi_skrzynka._pozycje_ift1r(cfg, conn, DZIEN_ZESTAWIENIA)

    assert [p.identyfikator for p in pozycje] == ["placowe:ift1r:2026:nierezydent"]
    pozycja = pozycje[0]
    assert pozycja.termin == date(2027, 3, 1)
    assert pozycja.kategoria == "Terminy"
    assert "10000" in pozycja.zdanie and "1900" in pozycja.zdanie

    zestawienie = uslugi_ift.zestawienie(cfg, conn, 2026)
    assert [(w.wspolnik, str(w.kwota), str(w.pit)) for w in zestawienie.ift1r] == [
        ("Wspólnik Niemiec", "10000", "1900")
    ]
    linie = uslugi_ift.linie_zestawienia(zestawienie)
    assert linie[0].startswith("IFT-1R za 2026 r.")
    assert "kraj DE" in linie[1] and "kwota 10000 zł  podatek 1900 zł" in linie[1]


def test_przypadek_2_wspolnik_z_polski_nie_ma_pozycji_ift(spolka):
    cfg, conn = spolka
    _ustaw(cfg, conn, odbiorca="Wspólnik Polak", kraj="PL")
    _dywidenda(cfg, conn, wspolnik="Wspólnik Polak")

    assert uslugi_skrzynka._pozycje_ift1r(cfg, conn, DZIEN_ZESTAWIENIA) == ()
    zestawienie = uslugi_ift.zestawienie(cfg, conn, 2026)
    assert zestawienie.ift1r == zestawienie.ift2r == zestawienie.bez_rezydencji == ()


def test_przypadek_3_wyplata_bez_rezydencji_daje_pytanie(spolka):
    cfg, conn = spolka
    _dywidenda(cfg, conn, wspolnik="Wspólnik Bez Odpowiedzi")

    pozycje = uslugi_skrzynka._pozycje_ift1r(cfg, conn, DZIEN_ZESTAWIENIA)

    assert [p.identyfikator for p in pozycje] == ["placowe:ift1r:2026:bez-rezydencji"]
    assert pozycje[0].kategoria == "Do decyzji"
    assert pozycje[0].termin == date(2027, 3, 1)
    assert "place rezydencja ustaw" in pozycje[0].zdanie


def test_nierezydent_osoba_prawna_daje_ift2r_z_terminem_31_marca(spolka):
    """Wiersz dywidendy 50 000 zł dla spółki z DE w 2026 r., zapisany przed odmową dla osoby prawnej: podatek
    19 % = 9 500 zł. IFT-2R do końca marca 2027 r. (art. 26 ust. 3a CIT), 31.03.2027 r. to środa, więc bez przesunięcia."""
    cfg, conn = spolka
    _ustaw(cfg, conn, odbiorca="Spółka Niemiecka", osoba="prawna", kraj="DE")
    _wiersz_osoby_prawnej_sprzed_odmowy(conn, data_wyplaty=date(2026, 7, 15), kwota_zl=50000)

    pozycje = uslugi_skrzynka._pozycje_ift1r(cfg, conn, DZIEN_ZESTAWIENIA)

    assert [p.identyfikator for p in pozycje] == ["placowe:ift2r:2026:nierezydent"]
    assert pozycje[0].termin == date(2027, 3, 31)
    assert pozycje[0].kategoria == "Terminy"
    assert pozycje[0].termin_tekst != ""
    assert "art. 26 ust. 3 pkt 2 i ust. 3a CIT" in pozycje[0].zdanie
    assert "50000" in pozycje[0].zdanie and "9500" in pozycje[0].zdanie
    assert "termin i wzór" not in pozycje[0].zdanie


def test_ift2r_zostaje_w_skrzynce_po_terminie_ift1r(spolka):
    """Po 1.03.2027 r. termin IFT-1R minął, ale IFT-2R ma osobny termin 31.03.2027 r.: 20.03 pozycja IFT-2R jest w skrzynce."""
    cfg, conn = spolka
    _ustaw(cfg, conn, odbiorca="Spółka Niemiecka", osoba="prawna", kraj="DE")
    _wiersz_osoby_prawnej_sprzed_odmowy(conn, data_wyplaty=date(2026, 7, 15), kwota_zl=50000)

    pozycje = uslugi_skrzynka._pozycje_ift1r(cfg, conn, date(2027, 3, 20))

    assert [p.identyfikator for p in pozycje] == ["placowe:ift2r:2026:nierezydent"]
    assert pozycje[0].termin == date(2027, 3, 31)


def test_odsetki_od_pozyczki_z_certyfikatem_daja_notke(spolka):
    """Odsetki 1 000 zł od pożyczki wspólnika z DE z certyfikatem: 19 % = 190 zł (art. 30a ust. 1 pkt 1 PIT).
    Stawkę z umowy o unikaniu podwójnego opodatkowania ustala człowiek, tak jak przy dywidendzie."""
    cfg, conn = spolka
    _ustaw(cfg, conn, cert_data=date(2026, 1, 10), cert_wazny_do=date(2027, 1, 9))

    wynik = uslugi_dywidenda.zapisz_odsetki_wspolnika(
        cfg,
        conn,
        kontekst=kontekst_testowy("odsetki", nip=NIP_TESTOWY_SPOLKA),
        wspolnik="Wspólnik Niemiec",
        kwota=Decimal("1000"),
        data_wyplaty=date(2026, 7, 15),
    )

    assert wynik.pit == Decimal("190")
    assert any("wymaga decyzji człowieka" in tekst for tekst in wynik.ostrzezenia)


def test_dywidenda_zostaje_z_rezydencja_z_dnia_wyplaty(spolka):
    """Dywidenda 10 000 zł dla wspólnika z DE w 2026 r.: podatek 19 % = 1 900 zł. Wspólnik przenosi się do PL,
    kartoteka dostaje PL. Zestawienie za 2026 r. nadal ma tę wypłatę w IFT-1R z DE; przed poprawką znikała (`continue`)."""
    cfg, conn = spolka
    _ustaw(cfg, conn)
    _dywidenda(cfg, conn)
    _ustaw(cfg, conn, kraj="PL")

    zestawienie = uslugi_ift.zestawienie(cfg, conn, 2026)
    assert [(w.wspolnik, str(w.kwota), str(w.pit), w.rezydencja.kraj) for w in zestawienie.ift1r] == [
        ("Wspólnik Niemiec", "10000", "1900", "DE")
    ]
    assert zestawienie.bez_rezydencji == ()


def test_wyplata_bez_rezydencji_dostaje_wpisana_i_zostaje_przy_zmianie(spolka):
    """Dywidenda 10 000 zł zapisana przed wpisaniem rezydencji: zestawienie pyta o nią (`bez_rezydencji`). Wpis DE
    uzupełnia wypłatę (1 900 zł). Późniejsza zmiana kraju na PL nie przenosi jej do innej deklaracji."""
    cfg, conn = spolka
    _dywidenda(cfg, conn)
    zestawienie = uslugi_ift.zestawienie(cfg, conn, 2026)
    assert [w.wspolnik for w in zestawienie.bez_rezydencji] == ["Wspólnik Niemiec"]

    _ustaw(cfg, conn)
    zestawienie = uslugi_ift.zestawienie(cfg, conn, 2026)
    assert zestawienie.bez_rezydencji == ()
    assert [(str(w.kwota), str(w.pit), w.rezydencja.kraj) for w in zestawienie.ift1r] == [("10000", "1900", "DE")]

    _ustaw(cfg, conn, kraj="PL")
    zestawienie = uslugi_ift.zestawienie(cfg, conn, 2026)
    assert [(str(w.kwota), str(w.pit), w.rezydencja.kraj) for w in zestawienie.ift1r] == [("10000", "1900", "DE")]


def test_odsetki_zostaja_z_rezydencja_z_dnia_wyplaty(spolka):
    """Odsetki 1 000 zł od pożyczki wspólnika z DE: 19 % = 190 zł. Zmiana kraju na PL nie usuwa ich z IFT-1R za 2026 r."""
    cfg, conn = spolka
    _ustaw(cfg, conn)
    uslugi_dywidenda.zapisz_odsetki_wspolnika(
        cfg,
        conn,
        kontekst=kontekst_testowy("odsetki", nip=NIP_TESTOWY_SPOLKA),
        wspolnik="Wspólnik Niemiec",
        kwota=Decimal("1000"),
        data_wyplaty=date(2026, 7, 15),
    )
    _ustaw(cfg, conn, kraj="PL")

    zestawienie = uslugi_ift.zestawienie(cfg, conn, 2026)
    assert [(w.rodzaj, str(w.kwota), str(w.pit), w.rezydencja.kraj) for w in zestawienie.ift1r] == [
        ("odsetki", "1000", "190", "DE")
    ]


def test_adapter_okna_i_strony_zdejmuje_powiazanie_przez_odlacz(spolka):
    """Okno i strona wołają adapter, nie CLI. Bez `odlacz` w adapterze przypięta osoba z umowy zostaje na stałe
    (kolejny zapis odmawia `ubezpieczony_inny`). Adapter przekazuje zdjęcie do usługi."""
    cfg, conn = spolka
    osoba = _osoba_umowy(conn, _umowa_dzielo(cfg, conn))
    _ustaw(cfg, conn, odbiorca="Ludmila Testova", kraj="CZ", ubezpieczony_id=osoba)

    zdjeta = polecenia.zapisz_rezydencje_odbiorcy(
        cfg,
        conn,
        kontekst=kontekst_testowy("rezydencja", nip=NIP_TESTOWY_SPOLKA),
        odbiorca="Ludmila Testova",
        osoba="fizyczna",
        kraj="CZ",
        odlacz=True,
    )
    assert zdjeta.ubezpieczony_id is None
    assert uslugi_rezydencja.dla_ubezpieczonego(conn, osoba) is None


def test_lista_rezydencji_w_adapterze_pokazuje_wiersz_z_certyfikatem(spolka):
    """Lista dla okna i strony ma ten sam wiersz co CLI `place rezydencja lista`: osoba, kraj i certyfikat z datą."""
    cfg, conn = spolka
    _ustaw(cfg, conn, odbiorca="Alfa", kraj="NL", cert_data=date(2026, 1, 10), cert_wazny_do=date(2027, 1, 9))

    linie = polecenia.lista_rezydencji_odbiorcow(
        cfg, conn, kontekst=kontekst_testowy("lista", nip=NIP_TESTOWY_SPOLKA)
    )
    assert linie == (
        "Alfa  osoba fizyczna  kraj NL  certyfikat od 2026-01-10 do 2027-01-09: stawkę z umowy ustala człowiek",
    )


def test_odsetki_bez_certyfikatu_nie_maja_notki(spolka):
    cfg, conn = spolka
    wynik = uslugi_dywidenda.zapisz_odsetki_wspolnika(
        cfg,
        conn,
        kontekst=kontekst_testowy("odsetki", nip=NIP_TESTOWY_SPOLKA),
        wspolnik="Wspólnik bez wpisu",
        kwota=Decimal("1000"),
        data_wyplaty=date(2026, 7, 15),
    )
    assert wynik.ostrzezenia == ()


def _umowa_dzielo(cfg, conn, nip: str = NIP_TESTOWY_SPOLKA) -> int:
    """Umowa o dzieło bez składek (art. 6 ust. 1 pkt 4 ustawy o systemie ubezpieczeń społecznych)."""
    return uslugi_place.zapisz_umowe_placowa(
        cfg,
        conn,
        kontekst=kontekst_testowy("umowa", nip=nip),
        imie="Ludmila",
        nazwisko="Testova",
        pesel=PESEL_TESTOWY,
        rodzaj="umowa_o_dzielo",
        obowiazuje_od_tekst="2026-01-01",
        obowiazuje_do_tekst=None,
        wynagradzany=True,
        kod_tytulu=None,
        kup="procent20",
        pit2=False,
        ppk="nie_uczestniczy",
        dobrowolne_chorobowe=False,
        dzielo_na_rzecz_pracodawcy=False,
        naleznosc_umowy_tekst="3000,00",
    )


def _wyplac_z_listy(cfg, conn, umowa_id: int, brutto: str) -> None:
    """Zatwierdzona lista za czerwiec 2026 r., wypłata 10.06.2026 r."""
    lista_id = uslugi_place.utworz_liste_plac(
        cfg,
        conn,
        kontekst=kontekst_testowy("lista", nip=NIP_TESTOWY_SPOLKA),
        miesiac_tekst="2026-06",
        data_wyplaty_tekst="2026-06-10",
        numer_tekst="6/2026",
    )
    uslugi_place.dodaj_pozycje_listy_plac(
        cfg,
        conn,
        kontekst=kontekst_testowy("pozycja", nip=NIP_TESTOWY_SPOLKA),
        lista_id=lista_id,
        umowa_id=umowa_id,
        brutto_tekst=brutto,
    )
    uslugi_place.zatwierdz_liste_plac(
        cfg,
        conn,
        kontekst=kontekst_testowy("zatwierdzenie", nip=NIP_TESTOWY_SPOLKA),
        lista_id=lista_id,
        dzisiaj=date(2026, 6, 10),
    )


def _osoba_umowy(conn, umowa_id: int) -> int:
    return int(conn.execute("SELECT ubezpieczony_id FROM umowa_placowa WHERE id = ?", (umowa_id,)).fetchone()[0])


def test_dzielo_nierezydenta_z_listy_daje_wiersz_ift1r(spolka):
    """Dzieło 3 000 zł dla osoby z CZ: ryczałt 20 % przychodu z art. 29 ust. 1 pkt 1 PIT, 3 000 × 20 % = 600 zł.
    Ten sam ubezpieczony z PL: brak wiersza IFT."""
    cfg, conn = spolka
    umowa_id = _umowa_dzielo(cfg, conn)
    osoba = _osoba_umowy(conn, umowa_id)
    _ustaw(cfg, conn, odbiorca="Ludmila Testova", kraj="CZ", ubezpieczony_id=osoba)
    _wyplac_z_listy(cfg, conn, umowa_id, "3000.00")

    # Lista potrąca to, co IFT wykazuje: 600 zł to ryczałt, a nie zaliczka 288 zł jak dla rezydenta.
    zaliczka_na_liscie = conn.execute(
        "SELECT zaliczka FROM pozycja_listy_plac WHERE umowa_placowa_id = ?", (umowa_id,)
    ).fetchone()[0]
    assert Decimal(str(zaliczka_na_liscie)) == Decimal("600")

    zestawienie = uslugi_ift.zestawienie(cfg, conn, 2026)
    assert [(w.wspolnik, w.rodzaj, str(w.kwota), str(w.pit)) for w in zestawienie.ift1r] == [
        ("Ludmila Testova", "dzielo", "3000", "600")
    ]
    linie = uslugi_ift.linie_zestawienia(zestawienie)
    assert "kwota 3000 zł  podatek 600 zł" in linie[1]

    pozycje = uslugi_skrzynka._pozycje_ift1r(cfg, conn, DZIEN_ZESTAWIENIA)
    assert [p.identyfikator for p in pozycje] == ["placowe:ift1r:2026:nierezydent"]
    assert "3000" in pozycje[0].zdanie and "600" in pozycje[0].zdanie

    _ustaw(cfg, conn, odbiorca="Ludmila Testova", kraj="PL", ubezpieczony_id=osoba)
    zestawienie = uslugi_ift.zestawienie(cfg, conn, 2026)
    assert zestawienie.ift1r == zestawienie.ift2r == zestawienie.bez_rezydencji == ()


def test_wyplata_z_umowy_bez_rezydencji_to_pytanie_bez_podatku_jako_faktu(spolka):
    cfg, conn = spolka
    umowa_id = _umowa_dzielo(cfg, conn)
    _wyplac_z_listy(cfg, conn, umowa_id, "3000.00")

    zestawienie = uslugi_ift.zestawienie(cfg, conn, 2026)
    assert zestawienie.ift1r == zestawienie.ift2r == ()
    assert [w.rodzaj for w in zestawienie.bez_rezydencji] == ["dzielo"]
    linie = uslugi_ift.linie_zestawienia(zestawienie)
    # Kwota z listy liczona jak dla rezydenta: (3000 - KUP 20 % = 2400) x 12 % = 288 zł.
    assert "zaliczka z listy 288 zł" in linie[-1]


def test_powiazanie_z_kartoteka_odmawia_zlych_wpisow(spolka):
    cfg, conn = spolka
    osoba = _osoba_umowy(conn, _umowa_dzielo(cfg, conn))
    with pytest.raises(NieprawidloweDaneError):
        _ustaw(cfg, conn, odbiorca="Ludmila Testova", osoba="prawna", kraj="NL", ubezpieczony_id=osoba)
    with pytest.raises(NieprawidloweDaneError):
        _ustaw(cfg, conn, odbiorca="Ludmila Testova", ubezpieczony_id=987654)
    _ustaw(cfg, conn, odbiorca="Ludmila Testova", ubezpieczony_id=osoba)
    with pytest.raises(NieprawidloweDaneError):
        _ustaw(cfg, conn, odbiorca="Ludmila T.", ubezpieczony_id=osoba)
    # Zmiana kraju bez podawania numeru nie zdejmuje powiązania z kartoteką.
    _ustaw(cfg, conn, odbiorca="Ludmila Testova", kraj="SK")
    wiersz = uslugi_rezydencja.dla_ubezpieczonego(conn, osoba)
    assert wiersz is not None and (wiersz.odbiorca, wiersz.kraj) == ("Ludmila Testova", "SK")
    with pytest.raises(NieprawidloweDaneError):
        _ustaw(cfg, conn, odbiorca="Ludmila Testova", osoba="prawna", kraj="SK")
    assert conn.execute("SELECT count(*) FROM rezydencja_odbiorcy").fetchone()[0] == 1


def test_certyfikat_pokazuje_informacje_o_stawce_z_umowy(spolka):
    cfg, conn = spolka
    _ustaw(cfg, conn, cert_data=date(2026, 1, 10), cert_wazny_do=date(2027, 1, 9))

    wynik = _dywidenda(cfg, conn)

    assert any("wymaga decyzji człowieka" in tekst for tekst in wynik.ostrzezenia)
    assert wynik.pit == Decimal("1900")
    pozycja = uslugi_skrzynka._pozycje_ift1r(cfg, conn, DZIEN_ZESTAWIENIA)[0]
    assert "Odbiorcy z certyfikatem rezydencji: Wspólnik Niemiec" in pozycja.zdanie


def test_certyfikat_niewazny_w_dniu_wyplaty_mowi_o_tym():
    rezydencja = uslugi_rezydencja.Rezydencja(
        odbiorca="Wspólnik Niemiec",
        osoba="fizyczna",
        kraj="DE",
        cert_data=date(2025, 1, 10),
        cert_wazny_do=date(2026, 1, 9),
    )
    tekst = uslugi_rezydencja.ostrzezenie_certyfikatu(rezydencja, date(2026, 7, 15))
    assert tekst is not None and "nie obejmuje dnia wypłaty 2026-07-15" in tekst
    assert uslugi_rezydencja.ostrzezenie_certyfikatu(
        uslugi_rezydencja.Rezydencja("X", "fizyczna", "DE", None, None), date(2026, 7, 15)
    ) is None


def test_lista_rezydencji_po_nazwie(spolka):
    cfg, conn = spolka
    _ustaw(cfg, conn, odbiorca="Zeta", kraj="DE")
    _ustaw(cfg, conn, odbiorca="Alfa", osoba="prawna", kraj="NL")

    lista = uslugi_rezydencja.lista(conn)

    assert [(r.odbiorca, r.kraj) for r in lista] == [("Alfa", "NL"), ("Zeta", "DE")]


def test_rezydencja_wpisana_po_policzeniu_pozycji_blokuje_zatwierdzenie(spolka):
    """Pozycja policzona jak dla rezydenta (zaliczka 288 zł), a potem wpisany nierezydent: lista nie może się
    zatwierdzić z tą zaliczką, bo ryczałt 20 % z art. 29 to 600 zł. Bez tej odmowy IFT wykazałby zaliczkę
    rezydenta jako podatek nierezydenta."""
    cfg, conn = spolka
    umowa_id = _umowa_dzielo(cfg, conn)
    osoba = _osoba_umowy(conn, umowa_id)
    lista_id = uslugi_place.utworz_liste_plac(
        cfg,
        conn,
        kontekst=kontekst_testowy("lista", nip=NIP_TESTOWY_SPOLKA),
        miesiac_tekst="2026-06",
        data_wyplaty_tekst="2026-06-10",
        numer_tekst="6/2026",
    )
    uslugi_place.dodaj_pozycje_listy_plac(
        cfg,
        conn,
        kontekst=kontekst_testowy("pozycja", nip=NIP_TESTOWY_SPOLKA),
        lista_id=lista_id,
        umowa_id=umowa_id,
        brutto_tekst="3000.00",
    )
    _ustaw(cfg, conn, odbiorca="Ludmila Testova", kraj="CZ", ubezpieczony_id=osoba)

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_place.zatwierdz_liste_plac(
            cfg,
            conn,
            kontekst=kontekst_testowy("zatwierdzenie", nip=NIP_TESTOWY_SPOLKA),
            lista_id=lista_id,
            dzisiaj=date(2026, 6, 10),
        )
    assert blad.value.kod == "place.ryczalt_nierezydenta"
    assert conn.execute("SELECT status FROM lista_plac WHERE id = ?", (lista_id,)).fetchone()[0] != "zatwierdzona"


def test_rezydencja_zmieniona_na_pl_po_policzeniu_ryczaltu_blokuje_zatwierdzenie(spolka):
    """Pozycja policzona ryczałtem 20 % (600 zł), a potem rezydencja zmieniona na PL. Kwota z listy nadal jest
    ryczałtem, więc sprawdza ją tylko zapisana podstawa: zatwierdzenie odmawia i pokazuje obie podstawy."""
    cfg, conn = spolka
    umowa_id = _umowa_dzielo(cfg, conn)
    osoba = _osoba_umowy(conn, umowa_id)
    _ustaw(cfg, conn, odbiorca="Ludmila Testova", kraj="CZ", ubezpieczony_id=osoba)
    lista_id = uslugi_place.utworz_liste_plac(
        cfg,
        conn,
        kontekst=kontekst_testowy("lista", nip=NIP_TESTOWY_SPOLKA),
        miesiac_tekst="2026-06",
        data_wyplaty_tekst="2026-06-10",
        numer_tekst="6/2026",
    )
    uslugi_place.dodaj_pozycje_listy_plac(
        cfg,
        conn,
        kontekst=kontekst_testowy("pozycja", nip=NIP_TESTOWY_SPOLKA),
        lista_id=lista_id,
        umowa_id=umowa_id,
        brutto_tekst="3000.00",
    )
    zapisana = conn.execute(
        "SELECT zaliczka, podstawa_zaliczki FROM pozycja_listy_plac WHERE umowa_placowa_id = ?", (umowa_id,)
    ).fetchone()
    assert (Decimal(str(zapisana[0])), zapisana[1]) == (Decimal("600"), "ryczalt_20")

    _ustaw(cfg, conn, odbiorca="Ludmila Testova", kraj="PL", ubezpieczony_id=osoba)
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_place.zatwierdz_liste_plac(
            cfg,
            conn,
            kontekst=kontekst_testowy("zatwierdzenie", nip=NIP_TESTOWY_SPOLKA),
            lista_id=lista_id,
            dzisiaj=date(2026, 6, 10),
        )
    assert blad.value.kod == "place.ryczalt_nierezydenta"
    assert "ryczałtu 20 %" in str(blad.value) and "skali zaliczki jak dla rezydenta" in str(blad.value)
    assert conn.execute("SELECT status FROM lista_plac WHERE id = ?", (lista_id,)).fetchone()[0] != "zatwierdzona"


def test_zmiana_rezydencji_po_zatwierdzeniu_nie_przenosi_podatku(spolka):
    """Dzieło 3 000 zł z CZ zatwierdzone z ryczałtem 600 zł (3 000 x 20 %, art. 29 ust. 1 pkt 1 PIT). Wpis PL po
    zatwierdzeniu nie przenosi tej kwoty do PIT-11 (zaliczka rezydenta) i nie zabiera jej z wiersza 1 PIT-8AR.
    IFT nie wykazuje jej jako ryczałtu, tylko zgłasza rozbieżność: podstawa z listy to ryczałt, a rezydencja PL."""
    cfg, conn = spolka
    umowa_id = _umowa_dzielo(cfg, conn)
    osoba = _osoba_umowy(conn, umowa_id)
    _ustaw(cfg, conn, odbiorca="Ludmila Testova", kraj="CZ", ubezpieczony_id=osoba)
    _wyplac_z_listy(cfg, conn, umowa_id, "3000.00")
    assert place_pit11.pozycje_zatwierdzone_roku(conn, 2026) == []
    assert [p.zaliczka for p in place_pit8ar.pozycje_ryczaltu_nierezydenta_roku(conn, 2026)] == [Decimal("600")]
    zestawienie = uslugi_ift.zestawienie(cfg, conn, 2026)
    assert [w.pit for w in zestawienie.ift1r] == [Decimal("600")]

    _ustaw(cfg, conn, odbiorca="Ludmila Testova", kraj="PL", ubezpieczony_id=osoba)
    assert place_pit11.pozycje_zatwierdzone_roku(conn, 2026) == []
    assert [p.zaliczka for p in place_pit8ar.pozycje_ryczaltu_nierezydenta_roku(conn, 2026)] == [Decimal("600")]
    zestawienie = uslugi_ift.zestawienie(cfg, conn, 2026)
    assert zestawienie.ift1r == ()
    assert [w.pit for w in zestawienie.rozbiezne] == [Decimal("600")]
    tekst = "\n".join(uslugi_ift.linie_zestawienia(zestawienie))
    assert "policzona jako ryczałt 20 % nierezydenta" in tekst
    assert "PIT-8AR" in tekst
    assert "ani do ryczałtu" not in tekst


def test_zaliczka_rezydenta_zostaje_w_pit11_po_wpisie_nierezydenta(spolka):
    """Dzieło 3 000 zł bez rezydencji, zatwierdzone jak dla rezydenta: zaliczka 288 zł = (3 000 - KUP 20 % = 2 400) x 12 %.
    Potem wpis CZ. PIT-11 zachowuje 288 zł, wiersz 1 PIT-8AR jej nie dostaje, a IFT nie wpisuje 288 zł jako ryczałtu,
    tylko zgłasza rozbieżność."""
    cfg, conn = spolka
    umowa_id = _umowa_dzielo(cfg, conn)
    osoba = _osoba_umowy(conn, umowa_id)
    _wyplac_z_listy(cfg, conn, umowa_id, "3000.00")
    assert [Decimal(str(p.zaliczka)) for p in place_pit11.pozycje_zatwierdzone_roku(conn, 2026)] == [Decimal("288")]

    _ustaw(cfg, conn, odbiorca="Ludmila Testova", kraj="CZ", ubezpieczony_id=osoba)
    assert [Decimal(str(p.zaliczka)) for p in place_pit11.pozycje_zatwierdzone_roku(conn, 2026)] == [Decimal("288")]
    assert place_pit8ar.pozycje_ryczaltu_nierezydenta_roku(conn, 2026) == []
    zestawienie = uslugi_ift.zestawienie(cfg, conn, 2026)
    assert zestawienie.ift1r == ()
    assert [w.pit for w in zestawienie.rozbiezne] == [Decimal("288")]
    tekst = "\n".join(uslugi_ift.linie_zestawienia(zestawienie))
    assert "policzona jak dla rezydenta" in tekst
    assert "ani do ryczałtu" not in tekst


def _powolanie(cfg, conn, *, pesel: str) -> int:
    """Powołanie członka zarządu (art. 13 pkt 7 PIT): wynagradzane, bez innego płatnika."""
    return uslugi_place.zapisz_umowe_placowa(
        cfg,
        conn,
        kontekst=kontekst_testowy("umowa", nip=NIP_TESTOWY_SPOLKA),
        imie="Pawel",
        nazwisko="Zarzadzajacy",
        pesel=pesel,
        rodzaj="powolanie",
        obowiazuje_od_tekst="2026-01-01",
        obowiazuje_do_tekst=None,
        wynagradzany=True,
        kod_tytulu="225000",
        kup="podstawowe",
        pit2=False,
        ppk="nie_uczestniczy",
        dobrowolne_chorobowe=False,
        zarzad_inny_platnik=False,
        wymiar_etatu=None,
    )


def test_powolanie_nierezydenta_ryczalt_20_i_suma_z_list_rowna_sie_deklaracjom(spolka):
    """Ręcznie: powołanie członka zarządu z DE, 5 000 zł: ryczałt 20 % = 1 000 zł (art. 29 ust. 1 pkt 1 PIT,
    art. 13 pkt 7). Dzieło 3 000 zł z CZ: 600 zł. Razem na liście 1 600 zł. PIT-11 nie zawiera żadnej z tych pozycji,
    wiersz 1 PIT-8AR i zestawienie IFT dają po 1 600 zł, więc suma z list równa się sumie w deklaracjach."""
    cfg, conn = spolka
    zarzad = _powolanie(cfg, conn, pesel=PESEL_DRUGI)
    _ustaw(cfg, conn, odbiorca="Pawel Zarzadzajacy", kraj="DE", ubezpieczony_id=_osoba_umowy(conn, zarzad))
    dzielo = _umowa_dzielo(cfg, conn)
    _ustaw(cfg, conn, odbiorca="Ludmila Testova", kraj="CZ", ubezpieczony_id=_osoba_umowy(conn, dzielo))
    lista_id = uslugi_place.utworz_liste_plac(
        cfg,
        conn,
        kontekst=kontekst_testowy("lista", nip=NIP_TESTOWY_SPOLKA),
        miesiac_tekst="2026-06",
        data_wyplaty_tekst="2026-06-10",
        numer_tekst="6/2026",
    )
    for umowa_id, brutto in ((zarzad, "5000.00"), (dzielo, "3000.00")):
        uslugi_place.dodaj_pozycje_listy_plac(
            cfg,
            conn,
            kontekst=kontekst_testowy("pozycja", nip=NIP_TESTOWY_SPOLKA),
            lista_id=lista_id,
            umowa_id=umowa_id,
            brutto_tekst=brutto,
        )
    uslugi_place.zatwierdz_liste_plac(
        cfg,
        conn,
        kontekst=kontekst_testowy("zatwierdzenie", nip=NIP_TESTOWY_SPOLKA),
        lista_id=lista_id,
        dzisiaj=date(2026, 6, 10),
    )

    z_list = conn.execute(
        "SELECT SUM(p.zaliczka) FROM pozycja_listy_plac p JOIN lista_plac l ON l.id = p.lista_plac_id "
        "WHERE l.status = 'zatwierdzona'"
    ).fetchone()[0]
    assert Decimal(str(z_list)) == Decimal("1600")
    wiersz_1 = sum((p.zaliczka for p in place_pit8ar.pozycje_ryczaltu_nierezydenta_roku(conn, 2026)), Decimal(0))
    assert wiersz_1 == Decimal("1600")
    assert place_pit11.pozycje_zatwierdzone_roku(conn, 2026) == []
    zestawienie = uslugi_ift.zestawienie(cfg, conn, 2026)
    assert sorted(w.rodzaj for w in zestawienie.ift1r) == ["dzielo", "powolanie"]
    assert sum((w.pit for w in zestawienie.ift1r), Decimal(0)) == Decimal("1600")
    assert zestawienie.rozbiezne == ()


#: Drugi fikcyjny PESEL o poprawnej sumie kontrolnej (ta sama reguła co `_pesel_nr` w innych testach).
PESEL_DRUGI = "03010100108"


def _druga_osoba(cfg, conn, *, imie: str, nazwisko: str) -> int:
    """Osoba z kartoteki o innym PESEL-u i zadanym imieniu i nazwisku; zwraca jej numer osoby."""
    umowa_id = uslugi_place.zapisz_umowe_placowa(
        cfg,
        conn,
        kontekst=kontekst_testowy("umowa", nip=NIP_TESTOWY_SPOLKA),
        imie=imie,
        nazwisko=nazwisko,
        pesel=PESEL_DRUGI,
        rodzaj="umowa_o_dzielo",
        obowiazuje_od_tekst="2026-01-01",
        obowiazuje_do_tekst=None,
        wynagradzany=True,
        kod_tytulu=None,
        kup="procent20",
        pit2=False,
        ppk="nie_uczestniczy",
        dobrowolne_chorobowe=False,
        dzielo_na_rzecz_pracodawcy=False,
    )
    return _osoba_umowy(conn, umowa_id)


def test_numer_innej_osoby_odmawia_bo_nazwa_sie_nie_zgadza(spolka):
    """Numer z `place umowa lista` to numer umowy, a numer osoby to inny numer. Gdy wybrany numer należy do innej
    osoby, zapis odmawia: wypłaty nie trafiają do cudzej rezydencji. Nazwa w odwrotnej kolejności to ta sama osoba."""
    cfg, conn = spolka
    osoba = _osoba_umowy(conn, _umowa_dzielo(cfg, conn))
    inna = _druga_osoba(cfg, conn, imie="Jan", nazwisko="Kowalski")
    with pytest.raises(NieprawidloweDaneError) as blad:
        _ustaw(cfg, conn, odbiorca="Ludmila Testova", kraj="CZ", ubezpieczony_id=inna)
    assert blad.value.kod == "rezydencja.ubezpieczony_nazwa"
    assert conn.execute("SELECT count(*) FROM rezydencja_odbiorcy").fetchone()[0] == 0

    zapisana = _ustaw(cfg, conn, odbiorca="Testova Ludmila", kraj="CZ", ubezpieczony_id=osoba)
    assert zapisana.ubezpieczony_id == osoba


def test_dwie_osoby_o_tej_samej_nazwie_nie_nadpisuja_sobie_wpisu(spolka):
    """Dwie osoby z kartoteki o nazwisku Ludmila Testova: drugi zapis z jej numerem nie zmienia kraju pierwszej."""
    cfg, conn = spolka
    pierwsza = _osoba_umowy(conn, _umowa_dzielo(cfg, conn))
    druga = _druga_osoba(cfg, conn, imie="Ludmila", nazwisko="Testova")
    _ustaw(cfg, conn, odbiorca="Ludmila Testova", kraj="CZ", ubezpieczony_id=pierwsza)
    with pytest.raises(NieprawidloweDaneError) as blad:
        _ustaw(cfg, conn, odbiorca="Ludmila Testova", kraj="DE", ubezpieczony_id=druga)
    assert blad.value.kod == "rezydencja.ubezpieczony_inny"
    assert uslugi_rezydencja.dla_ubezpieczonego(conn, pierwsza).kraj == "CZ"
    assert uslugi_rezydencja.dla_ubezpieczonego(conn, druga) is None


def test_przypiecie_do_wpisu_bez_powiazania_nie_zmienia_jego_danych(spolka):
    """Wpis po nazwie (np. wspólnika) z krajem DE. Przypięcie zlecenia o tej nazwie z krajem PL zmieniłoby
    rezydencję wspólnika, więc odmowa; z tymi samymi danymi przypięcie przechodzi."""
    cfg, conn = spolka
    osoba = _osoba_umowy(conn, _umowa_dzielo(cfg, conn))
    _ustaw(cfg, conn, odbiorca="Ludmila Testova", kraj="DE")
    with pytest.raises(NieprawidloweDaneError) as blad:
        _ustaw(cfg, conn, odbiorca="Ludmila Testova", kraj="PL", ubezpieczony_id=osoba)
    assert blad.value.kod == "rezydencja.ubezpieczony_nadpisanie"
    assert uslugi_rezydencja.dla_odbiorcy(conn, "Ludmila Testova").kraj == "DE"

    zapisana = _ustaw(cfg, conn, odbiorca="Ludmila Testova", kraj="DE", ubezpieczony_id=osoba)
    assert zapisana.ubezpieczony_id == osoba


def test_odlacz_zdejmuje_powiazanie_jawnie(spolka):
    """Powiązanie zostaje, gdy kolejny wpis go nie podaje. Zdjęcie idzie tylko przez `odlacz`, a numer i zdjęcie naraz
    to odmowa. Przy zdjętym powiązaniu wypłaty z umowy znów są bez rezydencji."""
    cfg, conn = spolka
    umowa_id = _umowa_dzielo(cfg, conn)
    osoba = _osoba_umowy(conn, umowa_id)
    _ustaw(cfg, conn, odbiorca="Ludmila Testova", kraj="CZ", ubezpieczony_id=osoba)
    assert _ustaw(cfg, conn, odbiorca="Ludmila Testova", kraj="CZ").ubezpieczony_id == osoba
    with pytest.raises(NieprawidloweDaneError) as blad:
        _ustaw(cfg, conn, odbiorca="Ludmila Testova", kraj="CZ", ubezpieczony_id=osoba, odlacz=True)
    assert blad.value.kod == "rezydencja.ubezpieczony_odlacz"

    zdjeta = _ustaw(cfg, conn, odbiorca="Ludmila Testova", kraj="CZ", odlacz=True)
    assert zdjeta.ubezpieczony_id is None
    assert uslugi_rezydencja.dla_ubezpieczonego(conn, osoba) is None
    _wyplac_z_listy(cfg, conn, umowa_id, "3000.00")
    zestawienie = uslugi_ift.zestawienie(cfg, conn, 2026)
    assert [w.rodzaj for w in zestawienie.bez_rezydencji] == ["dzielo"]


def test_wyplata_z_umowy_po_samej_nazwie_zostaje_pytaniem_w_skrzynce(spolka):
    """Skrzynka mówi o wypłatach z umów osobno i każe podać numer osoby. Wpis po samej nazwie nie łączy wypłaty z
    umową: pytanie zostaje. Z numerem pytanie znika."""
    cfg, conn = spolka
    umowa_id = _umowa_dzielo(cfg, conn)
    osoba = _osoba_umowy(conn, umowa_id)
    _wyplac_z_listy(cfg, conn, umowa_id, "3000.00")
    _ustaw(cfg, conn, odbiorca="Ludmila Testova", kraj="CZ")

    zestawienie = uslugi_ift.zestawienie(cfg, conn, 2026)
    assert [w.rodzaj for w in zestawienie.bez_rezydencji] == ["dzielo"]
    assert f"osoba nr {osoba}" in uslugi_ift.linie_zestawienia(zestawienie)[-1]
    pozycja = [
        p
        for p in uslugi_skrzynka._pozycje_ift1r(cfg, conn, DZIEN_ZESTAWIENIA)
        if p.identyfikator == "placowe:ift1r:2026:bez-rezydencji"
    ]
    assert len(pozycja) == 1
    assert "wypłat z umów" in pozycja[0].zdanie and "wspólników" not in pozycja[0].zdanie
    assert "--ubezpieczony" in pozycja[0].zdanie and "sama nazwa nie łączy" in pozycja[0].zdanie

    _ustaw(cfg, conn, odbiorca="Ludmila Testova", kraj="CZ", ubezpieczony_id=osoba)
    pozostale = [
        p
        for p in uslugi_skrzynka._pozycje_ift1r(cfg, conn, DZIEN_ZESTAWIENIA)
        if p.identyfikator == "placowe:ift1r:2026:bez-rezydencji"
    ]
    assert pozostale == []


def test_ift2r_po_terminie_zostaje_do_zlozenia(spolka):
    """Dywidenda 50 000 zł dla spółki z DE za 2026 r., podatek 19 % = 9 500 zł. Termin IFT-2R to 31.03.2027 r.;
    2.04.2027 r. w rejestrze złożeń nic nie ma, więc pozycja zostaje w „Terminach” z 2 dniami po terminie.
    Przed poprawką po 31.03 znikała bez wzmianki, a obowiązek przepadał po cichu, tak jak przy IFT-1R."""
    cfg, conn = spolka
    _ustaw(cfg, conn, odbiorca="Spółka Niemiecka", osoba="prawna", kraj="DE")
    _wiersz_osoby_prawnej_sprzed_odmowy(conn, data_wyplaty=date(2026, 7, 15), kwota_zl=50000)

    pozycje = uslugi_skrzynka._pozycje_ift1r(cfg, conn, date(2027, 4, 2))

    assert [(p.identyfikator, p.termin, p.kategoria, p.termin_tekst) for p in pozycje] == [
        ("placowe:ift2r:2026:nierezydent", date(2027, 3, 31), "Terminy", "Po terminie od 2 dni")
    ]
    assert "9500" in pozycje[0].zdanie
    assert "--rodzaj IFT-2R --okres 2026-12" in pozycje[0].zdanie


def test_ift2r_znika_po_zlozeniu_w_rejestrze(spolka):
    """Złożony IFT-2R za 2026 (odnotowany w rejestrze złożeń) zamyka pozycję przed terminem i po nim."""
    cfg, conn = spolka
    _ustaw(cfg, conn, odbiorca="Spółka Niemiecka", osoba="prawna", kraj="DE")
    _wiersz_osoby_prawnej_sprzed_odmowy(conn, data_wyplaty=date(2026, 7, 15), kwota_zl=50000)
    assert len(uslugi_skrzynka._pozycje_ift1r(cfg, conn, date(2027, 3, 20))) == 1

    uslugi_zlozenia.odnotuj(
        conn,
        kontekst=kontekst_testowy("zlozenia", nip=NIP_TESTOWY_SPOLKA),
        kanal="inny",
        rodzaj="IFT-2R",
        okres="2026-12",
        zlozono="2027-03-19",
    )

    assert uslugi_skrzynka._pozycje_ift1r(cfg, conn, date(2027, 3, 20)) == ()
    assert uslugi_skrzynka._pozycje_ift1r(cfg, conn, date(2027, 4, 2)) == ()


def test_ift2r_idzie_po_okresie_obrotowym_spolki_a_termin_3_miesiace_po_jego_koncu(spolka_rok_obrotowy_lipiec):
    """Okres 01.07.2026–30.06.2027. Dywidenda 10 000 zł wypłacona 15.07.2026 r. dla spółki z DE: podatek 19 % = 1 900 zł.
    Wypłata wchodzi do IFT-2R okresu 2026/2027, a nie roku kalendarzowego 2026. Termin to koniec trzeciego miesiąca po
    30.06.2027 r., czyli 30.09.2027 r. (art. 26 ust. 3a CIT; rok podatkowy to 12 miesięcy, art. 8 ust. 1 CIT). Skrzynka
    1.08.2027 r. pokazuje ten termin, a nie 31.03.2028 r."""
    cfg, conn = spolka_rok_obrotowy_lipiec
    _ustaw(cfg, conn, odbiorca="Spółka Niemiecka", osoba="prawna", kraj="DE")
    _wiersz_osoby_prawnej_sprzed_odmowy(conn, data_wyplaty=date(2026, 7, 15), kwota_zl=10000)

    assert uslugi_ift.zestawienie(cfg, conn, 2026).ift2r == ()
    zestawienie = uslugi_ift.zestawienie(cfg, conn, 2027)
    assert [(g.okres.data_od, g.okres.data_do, g.termin) for g in zestawienie.ift2r] == [
        (date(2026, 7, 1), date(2027, 6, 30), date(2027, 9, 30))
    ]
    assert [(w.wspolnik, str(w.kwota), str(w.pit)) for w in zestawienie.ift2r[0].wyplaty] == [
        ("Spółka Niemiecka", "10000", "1900")
    ]
    pozycje = uslugi_skrzynka._pozycje_ift1r(cfg, conn, date(2027, 8, 1))
    assert [(p.identyfikator, p.termin) for p in pozycje] == [
        ("placowe:ift2r:2026-07-01:2027-06-30:nierezydent", date(2027, 9, 30))
    ]


def test_osoba_prawna_bez_okresu_obrotowego_dostaje_pytanie_zamiast_ift2r(spolka):
    """Spółka ma okres 2026. Dywidenda 10 000 zł wypłacona 10.02.2027 r. dla spółki z DE nie ma okresu obejmującego
    ten dzień, więc nie wiadomo, który rok podatkowy i który IFT-2R. Program nie zgaduje: wypłata trafia do `bez_okresu`,
    a IFT-2R nie powstaje. Podatek 19 % = 1 900 zł."""
    cfg, conn = spolka
    _ustaw(cfg, conn, odbiorca="Spółka Niemiecka", osoba="prawna", kraj="DE")
    _wiersz_osoby_prawnej_sprzed_odmowy(conn, data_wyplaty=date(2027, 2, 10), kwota_zl=10000)

    zestawienie = uslugi_ift.zestawienie(cfg, conn, 2027)
    assert zestawienie.ift2r == ()
    assert [(w.wspolnik, str(w.kwota), str(w.pit)) for w in zestawienie.bez_okresu] == [
        ("Spółka Niemiecka", "10000", "1900")
    ]
    assert "bez okresu obrotowego" in uslugi_ift.linie_zestawienia(zestawienie)[0]


def test_ift1r_osoby_fizycznej_po_terminie_zostaje_w_skrzynce(spolka):
    """Osoba fizyczna nierezydent, dywidenda 10 000 zł, podatek 19 % = 1 900 zł (art. 30a ust. 1 pkt 4 PIT). IFT-1R za
    2026 r. do 1.03.2027 r. Dnia 20.03.2027 r. termin minął 19 dni wcześniej: pozycja zostaje z etykietą po terminie,
    bo program nie widzi złożenia IFT-1R i nie może uznać, że nic nie zalega."""
    cfg, conn = spolka
    _ustaw(cfg, conn)
    _dywidenda(cfg, conn)

    pozycje = uslugi_skrzynka._pozycje_ift1r(cfg, conn, date(2027, 3, 20))

    assert [p.identyfikator for p in pozycje] == ["placowe:ift1r:2026:nierezydent"]
    assert pozycje[0].termin == date(2027, 3, 1)
    assert pozycje[0].kategoria == "Terminy"
    assert pozycje[0].termin_tekst == "Po terminie od 19 dni"
    assert "10000" in pozycje[0].zdanie and "1900" in pozycje[0].zdanie


def test_pytanie_bez_rezydencji_zostaje_po_terminie_ift1r(spolka):
    """Dywidenda 10 000 zł dla wspólnika bez wpisanej rezydencji. 2.03.2027 r. termin IFT-1R (1.03) minął wczoraj, a
    pytanie zostaje: nie wiadomo, czy składać IFT-1R albo IFT-2R. Od 1.03 do 10.04.2027 r. to 40 dni, pytanie dalej jest."""
    cfg, conn = spolka
    _dywidenda(cfg, conn, wspolnik="Wspólnik Bez Odpowiedzi")

    wczoraj = uslugi_skrzynka._pozycje_ift1r(cfg, conn, date(2027, 3, 2))
    assert [p.identyfikator for p in wczoraj] == ["placowe:ift1r:2026:bez-rezydencji"]
    assert wczoraj[0].kategoria == "Do decyzji"
    assert wczoraj[0].termin_tekst == "Po terminie od wczoraj"

    pozniej = uslugi_skrzynka._pozycje_ift1r(cfg, conn, date(2027, 4, 10))
    assert [p.identyfikator for p in pozniej] == ["placowe:ift1r:2026:bez-rezydencji"]
    assert pozniej[0].termin == date(2027, 3, 1)
    assert pozniej[0].termin_tekst == "Po terminie od 40 dni"


def test_ift2r_spolki_po_terminie_zostaje_w_skrzynce(spolka):
    """Spółka nierezydent, dywidenda 50 000 zł, podatek 19 % = 9 500 zł. IFT-2R za 2026 r. do 31.03.2027 r. Dnia
    10.04.2027 r. termin minął 10 dni wcześniej: pozycja zostaje z etykietą po terminie."""
    cfg, conn = spolka
    _ustaw(cfg, conn, odbiorca="Spółka Niemiecka", osoba="prawna", kraj="DE")
    _wiersz_osoby_prawnej_sprzed_odmowy(conn, data_wyplaty=date(2026, 7, 15), kwota_zl=50000)

    pozycje = uslugi_skrzynka._pozycje_ift1r(cfg, conn, date(2027, 4, 10))

    assert [p.identyfikator for p in pozycje] == ["placowe:ift2r:2026:nierezydent"]
    assert pozycje[0].termin == date(2027, 3, 31)
    assert pozycje[0].termin_tekst == "Po terminie od 10 dni"
    assert "50000" in pozycje[0].zdanie and "9500" in pozycje[0].zdanie


def test_rozbieznosc_po_terminie_ift1r_zostaje_w_skrzynce(spolka):
    """Dzielo 3 000 zł z CZ zatwierdzone z ryczałtem 600 zł (3 000 x 20 %, art. 29 ust. 1 pkt 1 PIT), potem wpis PL: rozbieżność.
    Dnia 20.03.2027 r. termin IFT-1R (1.03) minął 19 dni wcześniej, a rozbieżność zostaje w skrzynce jako po terminie."""
    cfg, conn = spolka
    umowa_id = _umowa_dzielo(cfg, conn)
    osoba = _osoba_umowy(conn, umowa_id)
    _ustaw(cfg, conn, odbiorca="Ludmila Testova", kraj="CZ", ubezpieczony_id=osoba)
    _wyplac_z_listy(cfg, conn, umowa_id, "3000.00")
    _ustaw(cfg, conn, odbiorca="Ludmila Testova", kraj="PL", ubezpieczony_id=osoba)

    pozycje = uslugi_skrzynka._pozycje_ift1r(cfg, conn, date(2027, 3, 20))

    assert [p.identyfikator for p in pozycje] == ["placowe:ift1r:2026:rozbiezne"]
    assert pozycje[0].kategoria == "Do decyzji"
    assert pozycje[0].termin == date(2027, 3, 1)
    assert pozycje[0].termin_tekst == "Po terminie od 19 dni"
    assert "600" in pozycje[0].zdanie


def test_pozycja_listy_bez_rodzaju_zostawia_pozostale_terminy_ift(spolka):
    """Dywidenda 10 000 zł dla nierezydenta osoby fizycznej daje IFT-1R do 1.03.2027 (19 % = 1 900 zł). Zatwierdzona lista
    za czerwiec 2026 ma pozycję bez rodzaju umowy. Zamiast odmowy, która zabierała całe Terminarz, Skrzynka pokazuje jedną
    pozycję `ift:bez-rodzaju` z poleceniem `place lista pozycja-rodzaj`, a IFT-1R zostaje."""
    cfg, conn = spolka
    _ustaw(cfg, conn)
    _dywidenda(cfg, conn)
    umowa_id = _umowa_dzielo(cfg, conn)
    _ustaw(cfg, conn, odbiorca="Ludmila Testova", kraj="PL", ubezpieczony_id=_osoba_umowy(conn, umowa_id))
    _wyplac_z_listy(cfg, conn, umowa_id, "3000.00")
    pozycja_id = conn.execute("SELECT id FROM pozycja_listy_plac").fetchone()[0]
    conn.execute("UPDATE pozycja_listy_plac SET rodzaj_umowy = NULL")

    pozycje = uslugi_skrzynka._pozycje_ift1r(cfg, conn, DZIEN_ZESTAWIENIA)

    assert [p.identyfikator for p in pozycje] == ["placowe:ift1r:2026:nierezydent", "ift:bez-rodzaju"]
    assert pozycje[0].termin == date(2027, 3, 1)
    assert pozycje[1].kategoria == "Do zatwierdzenia"
    assert pozycje[1].naprawa == f"python -m eliczydlo place lista pozycja-rodzaj --id {pozycja_id} --rodzaj R"


def test_sama_pozycja_bez_rodzaju_w_roku_daje_pozycje_ift_bez_rodzaju(spolka):
    """Jedyna wypłata 2026 r. to zatwierdzona pozycja bez rodzaju umowy: rok nie wypada ze Skrzynki po cichu."""
    cfg, conn = spolka
    umowa_id = _umowa_dzielo(cfg, conn)
    _ustaw(cfg, conn, odbiorca="Ludmila Testova", kraj="PL", ubezpieczony_id=_osoba_umowy(conn, umowa_id))
    _wyplac_z_listy(cfg, conn, umowa_id, "3000.00")
    conn.execute("UPDATE pozycja_listy_plac SET rodzaj_umowy = NULL")

    pozycje = uslugi_skrzynka._pozycje_ift1r(cfg, conn, DZIEN_ZESTAWIENIA)

    assert [p.identyfikator for p in pozycje] == ["ift:bez-rodzaju"]
    assert pozycje[0].termin == date(2027, 3, 1)


@pytest.fixture
def spolka_dwa_okresy_z_2026(dwa_podmioty_jdg_i_spolka):
    """Dwa okresy obrotowe zaczynające się w 2026 r.: 01.01–30.06.2026 i 01.07.2026–30.06.2027. Klucz IFT-2R
    z roku początku zamykałby oba jednym wpisem; klucz z miesiącem końca rozdziela je."""
    wynik = dwa_podmioty_jdg_i_spolka.spolka
    cfg = core_config.wczytaj(sciezka_config=wynik.plik_config)
    conn = db.polacz(wynik.sciezka_bazy)
    conn.row_factory = sqlite3.Row
    ksiegi_model.otworz_okres(conn, nazwa="2026 I", data_od=date(2026, 1, 1), data_do=date(2026, 6, 30))
    ksiegi_model.otworz_okres(conn, nazwa="2026/2027", data_od=date(2026, 7, 1), data_do=date(2027, 6, 30))
    yield cfg, conn
    conn.close()


def test_ift1r_zlozony_zdejmuje_tylko_pozycje_nierezydenta(spolka):
    """Nierezydent osoba fizyczna (DE, dywidenda 10 000 zł) i wypłata bez rezydencji za 2026 r. Złożony IFT-1R zdejmuje
    pozycję nierezydenta, a pytanie o wypłatę bez rezydencji zostaje: IFT-1R nie zamyka obowiązku za wszystkich odbiorców."""
    cfg, conn = spolka
    _ustaw(cfg, conn)
    _dywidenda(cfg, conn)
    _dywidenda(cfg, conn, wspolnik="Wspólnik Bez Odpowiedzi")
    dzien = date(2027, 2, 21)
    assert [p.identyfikator for p in uslugi_skrzynka._pozycje_ift1r(cfg, conn, dzien)] == [
        "placowe:ift1r:2026:nierezydent",
        "placowe:ift1r:2026:bez-rezydencji",
    ]

    uslugi_zlozenia.odnotuj(
        conn,
        kontekst=kontekst_testowy("zlozenia", nip=NIP_TESTOWY_SPOLKA),
        kanal="inny",
        rodzaj="IFT-1R",
        okres="2026",
        zlozono="2027-02-20",
    )

    assert [p.identyfikator for p in uslugi_skrzynka._pozycje_ift1r(cfg, conn, dzien)] == [
        "placowe:ift1r:2026:bez-rezydencji"
    ]


def test_ift1r_zlozony_nie_zdejmuje_rozbieznosci(spolka):
    """Dzieło 3 000 zł z CZ zatwierdzone z ryczałtem 600 zł, potem wpis PL: rozbieżność. Złożony IFT-1R za 2026 r.
    nie zdejmuje rozbieżności: zdejmuje ją dopiero poprawa rezydencji albo listy."""
    cfg, conn = spolka
    umowa_id = _umowa_dzielo(cfg, conn)
    osoba = _osoba_umowy(conn, umowa_id)
    _ustaw(cfg, conn, odbiorca="Ludmila Testova", kraj="CZ", ubezpieczony_id=osoba)
    _wyplac_z_listy(cfg, conn, umowa_id, "3000.00")
    _ustaw(cfg, conn, odbiorca="Ludmila Testova", kraj="PL", ubezpieczony_id=osoba)
    dzien = date(2027, 3, 20)

    uslugi_zlozenia.odnotuj(
        conn,
        kontekst=kontekst_testowy("zlozenia", nip=NIP_TESTOWY_SPOLKA),
        kanal="inny",
        rodzaj="IFT-1R",
        okres="2026",
        zlozono="2027-02-20",
    )

    assert [p.identyfikator for p in uslugi_skrzynka._pozycje_ift1r(cfg, conn, dzien)] == [
        "placowe:ift1r:2026:rozbiezne"
    ]


def test_pytanie_bez_rezydencji_z_2026_wraca_w_2028(spolka):
    """Wypłata bez rezydencji z 2026 r. i skrzynka 2.01.2028 r.: IFT-1R za 2026 jest nadal w skrzynce, po terminie 1.03.2027 r.
    Przed poprawką pozycja znikała 1 stycznia 2028 r., bo skrzynka czytała tylko poprzedni rok. Opis wymienia odbiorcę z nazwiska."""
    cfg, conn = spolka
    _dywidenda(cfg, conn, wspolnik="Wspólnik Bez Odpowiedzi")

    pozycje = uslugi_skrzynka._pozycje_ift1r(cfg, conn, date(2028, 1, 2))

    assert [(p.identyfikator, p.kategoria, p.termin) for p in pozycje] == [
        ("placowe:ift1r:2026:bez-rezydencji", "Do decyzji", date(2027, 3, 1))
    ]
    assert pozycje[0].termin_tekst == "Po terminie od 307 dni"
    assert "Odbiorcy bez rezydencji: Wspólnik Bez Odpowiedzi." in pozycje[0].zdanie


def test_ift2r_z_2026_zostaje_do_zlozenia_w_2028(spolka):
    """Dywidenda 50 000 zł dla spółki z DE za 2026 r. Skrzynka 2.01.2028 r. pokazuje IFT-2R po terminie 31.03.2027 r.,
    dopóki nie ma złożenia za okres z miesiącem końca 2026-12."""
    cfg, conn = spolka
    _ustaw(cfg, conn, odbiorca="Spółka Niemiecka", osoba="prawna", kraj="DE")
    _wiersz_osoby_prawnej_sprzed_odmowy(conn, data_wyplaty=date(2026, 7, 15), kwota_zl=50000)

    pozycje = uslugi_skrzynka._pozycje_ift1r(cfg, conn, date(2028, 1, 2))

    assert [(p.identyfikator, p.termin, p.kategoria) for p in pozycje] == [
        ("placowe:ift2r:2026:nierezydent", date(2027, 3, 31), "Terminy")
    ]


def test_dwa_okresy_zaczynajace_sie_w_jednym_roku_maja_osobne_wpisy(spolka_dwa_okresy_z_2026):
    """Dwie wypłaty dla spółki z DE: 15.03.2026 r. w okresie 01.01–30.06.2026 i 15.09.2026 r. w okresie 01.07.2026–
    30.06.2027. Wpis IFT-2R za 2026-06 zamyka tylko pierwszy okres, drugi zostaje. Wpis za sam rok (2026) odmawia."""
    cfg, conn = spolka_dwa_okresy_z_2026
    _ustaw(cfg, conn, odbiorca="Spółka Niemiecka", osoba="prawna", kraj="DE")
    _wiersz_osoby_prawnej_sprzed_odmowy(
        conn, data_wyplaty=date(2026, 3, 15), kwota_zl=50000,
        uchwala=date(2026, 3, 1), dzien_dywidendy=date(2026, 3, 2),
    )
    _wiersz_osoby_prawnej_sprzed_odmowy(
        conn, data_wyplaty=date(2026, 9, 15), kwota_zl=50000,
        uchwala=date(2026, 9, 1), dzien_dywidendy=date(2026, 9, 2),
    )
    dzien = date(2027, 8, 1)
    pierwszy = "placowe:ift2r:2026-01-01:2026-06-30:nierezydent"
    drugi = "placowe:ift2r:2026-07-01:2027-06-30:nierezydent"
    assert [p.identyfikator for p in uslugi_skrzynka._pozycje_ift1r(cfg, conn, dzien)] == [pierwszy, drugi]

    uslugi_zlozenia.odnotuj(
        conn,
        kontekst=kontekst_testowy("zlozenia", nip=NIP_TESTOWY_SPOLKA),
        kanal="inny",
        rodzaj="IFT-2R",
        okres="2026-06",
        zlozono="2026-09-25",
    )

    assert [p.identyfikator for p in uslugi_skrzynka._pozycje_ift1r(cfg, conn, dzien)] == [drugi]
    with pytest.raises(NieprawidloweDaneError, match="RRRR-MM"):
        uslugi_zlozenia.odnotuj(
            conn,
            kontekst=kontekst_testowy("zlozenia", nip=NIP_TESTOWY_SPOLKA),
            kanal="inny",
            rodzaj="IFT-2R",
            okres="2026",
            zlozono="2027-08-02",
        )


def test_wpis_ift2r_w_starym_ksztalcie_nie_zamyka_pozycji_i_jest_widoczny(spolka):
    """Wpis IFT-2R z samym rokiem (kształt sprzed poprawki) nie zamyka pozycji za 2026 r., a skrzynka pokazuje go osobną
    sprawą do decyzji zamiast pominąć go po cichu."""
    cfg, conn = spolka
    _ustaw(cfg, conn, odbiorca="Spółka Niemiecka", osoba="prawna", kraj="DE")
    _wiersz_osoby_prawnej_sprzed_odmowy(conn, data_wyplaty=date(2026, 7, 15), kwota_zl=50000)
    conn.execute(
        "INSERT INTO zlozenie (kanal, rodzaj, okres, zlozono, status, zrodlo) "
        "VALUES ('inny', 'IFT-2R', '2026', '2027-03-19', 'przyjete', 'recznie')"
    )

    pozycje = uslugi_skrzynka._pozycje_ift1r(cfg, conn, date(2027, 3, 20))

    assert [p.identyfikator for p in pozycje] == [
        "placowe:ift2r:2026:nierezydent",
        "placowe:ift:wpisy-zlego-okresu",
    ]
    assert pozycje[1].kategoria == "Do decyzji"
    assert "z okresem w starym kształcie: 1." in pozycje[1].zdanie


@pytest.fixture
def spolka_okres_2025_2026(dwa_podmioty_jdg_i_spolka):
    """Spółka z okresem obrotowym 01.07.2025–30.06.2026, który kończy się w 2026 r. inaczej niż rok kalendarzowy."""
    wynik = dwa_podmioty_jdg_i_spolka.spolka
    cfg = core_config.wczytaj(sciezka_config=wynik.plik_config)
    conn = db.polacz(wynik.sciezka_bazy)
    conn.row_factory = sqlite3.Row
    ksiegi_model.otworz_okres(conn, nazwa="2025/2026", data_od=date(2025, 7, 1), data_do=date(2026, 6, 30))
    yield cfg, conn
    conn.close()


def test_osoba_prawna_bez_okresu_dostaje_pozycje_do_decyzji_w_skrzynce(spolka):
    """Spółka ma okres 2026. Dywidenda 10 000 zł wypłacona 10.02.2027 r. dla spółki z DE nie mieści się w żadnym okresie,
    podatek 19 % = 1 900 zł. W roku wypłaty pozycji nie ma. Od roku następnego jest pozycja „Do decyzji” bez terminu, bo
    IFT-2R bez okresu nie ma terminu. Po założeniu okresu 2027 pozycja znika, a pojawia się IFT-2R za ten okres."""
    cfg, conn = spolka
    _ustaw(cfg, conn, odbiorca="Spółka Niemiecka", osoba="prawna", kraj="DE")
    _wiersz_osoby_prawnej_sprzed_odmowy(conn, data_wyplaty=date(2027, 2, 10), kwota_zl=10000)

    przed_rokiem = [p.identyfikator for p in uslugi_skrzynka._pozycje_ift1r(cfg, conn, date(2027, 12, 31))]
    assert "placowe:ift2r:2027:bez-okresu" not in przed_rokiem

    pozycje = uslugi_skrzynka._pozycje_ift1r(cfg, conn, date(2028, 3, 2))
    assert [p.identyfikator for p in pozycje] == ["placowe:ift2r:2027:bez-okresu"]
    assert pozycje[0].kategoria == "Do decyzji"
    assert pozycje[0].termin is None
    assert "z dnia 10.02.2027" in pozycje[0].zdanie
    assert "10000" in pozycje[0].zdanie and "1900" in pozycje[0].zdanie
    assert pozycje[0].cel_nawigacji == "Wypłaty wspólników i z umów"

    ksiegi_model.otworz_okres(conn, nazwa="2027", data_od=date(2027, 1, 1), data_do=date(2027, 12, 31))
    po_okresie = [p.identyfikator for p in uslugi_skrzynka._pozycje_ift1r(cfg, conn, date(2028, 3, 2))]
    assert "placowe:ift2r:2027:bez-okresu" not in po_okresie
    assert "placowe:ift2r:2027:nierezydent" in po_okresie


def test_pytanie_bez_rezydencji_przy_okresie_obrotowym_podaje_zakres_dat_nie_rok(spolka_okres_2025_2026):
    """Okres 01.07.2025–30.06.2026. Dywidenda 5 000 zł wypłacona 15.10.2025 r. bez wpisanej rezydencji wchodzi do pytania
    za 2026 r., bo okres obrotowy kończy się w 2026 r. Zdanie nie może mówić „W 2026 r. było”, bo wypłata jest z 2025 r.
    Dywidenda za rok obrotowy 2024, uchwała 10.07.2025 r., dzień dywidendy 11.07.2025 r., więc warunki zapisu są
    spełnione."""
    cfg, conn = spolka_okres_2025_2026
    _dywidenda(
        cfg,
        conn,
        wspolnik="Wspólnik Bez Odpowiedzi",
        rok_obrotowy=2024,
        uchwala=date(2025, 7, 10),
        dzien_dywidendy=date(2025, 7, 11),
        kwota=Decimal("5000"),
        data_wyplaty=date(2025, 10, 15),
    )

    pozycje = uslugi_skrzynka._pozycje_ift1r(cfg, conn, date(2027, 3, 2))
    bez = [p for p in pozycje if p.identyfikator == "placowe:ift1r:2026:bez-rezydencji"]

    assert len(bez) == 1
    assert "z dnia 15.10.2025" in bez[0].zdanie
    assert "W 2026 r." not in bez[0].zdanie
    assert "5000" in bez[0].zdanie


def test_ift1r_po_zmianie_roku_zostaje_do_odnotowania_zlozenia(spolka):
    """Osoba fizyczna nierezydent, dywidenda 10 000 zł wypłacona 15.07.2026 r. IFT-1R za 2026 r. do 1.03.2027 r.
    (28.02.2027 r. to niedziela). W roku wypłaty pozycji nie ma: wypłaty są jeszcze niepełne. 1.01.2028 r. pozycja za
    2026 r. nadal stoi, 306 dni po terminie (mar 31 + kwi 30 + maj 31 + cze 30 + lip 31 + sie 31 + wrz 30 + paź 31 +
    lis 30 + gru 31 = 306). Po odnotowaniu złożenia IFT-1R za 2026 r. pozycja znika."""
    cfg, conn = spolka
    _ustaw(cfg, conn)
    _dywidenda(cfg, conn)

    assert [p.identyfikator for p in uslugi_skrzynka._pozycje_ift1r(cfg, conn, date(2026, 12, 31))] == []

    po_roku = uslugi_skrzynka._pozycje_ift1r(cfg, conn, date(2028, 1, 1))
    assert [p.identyfikator for p in po_roku] == ["placowe:ift1r:2026:nierezydent"]
    assert po_roku[0].termin == date(2027, 3, 1)
    assert po_roku[0].termin_tekst == "Po terminie od 306 dni"
    assert "IFT-1R" in po_roku[0].zdanie and "--rodzaj IFT-1R --okres 2026" in po_roku[0].zdanie

    uslugi_zlozenia.odnotuj(
        conn, kontekst=kontekst_testowy("zlozenie", nip=NIP_TESTOWY_SPOLKA), kanal="inny", rodzaj="IFT-1R",
        zlozono="2027-02-26", okres="2026",
    )
    assert uslugi_skrzynka._pozycje_ift1r(cfg, conn, date(2028, 1, 1)) == ()
