"""Usługa dywidendy i odsetek od pożyczki wspólnika na bazie: wiersz, termin i odmowa bez zapisu.

Liczby z przepisu, policzone ręcznie: dywidenda 10 000 zł, wypłata 15.07.2027, PIT 19 % = 1 900 zł,
wpłata do 20.08.2027 (art. 42 ust. 1 PIT), PIT-8AR do 31.01.2028 (art. 42 ust. 1a). Odsetki 5 000 zł,
wypłata 10.03.2027, PIT 950 zł, wpłata do 20.04.2027.

Usługa działa tylko dla spółki z o.o. Test na bazie spółki z fikstury `dwa_podmioty_jdg_i_spolka`,
a odmowa dla JDG sprawdzana jest na jej bazie: wiersz nie powstaje.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import date
from decimal import Decimal
from types import SimpleNamespace

import pytest

from eliczydlo.bledy import NieprawidloweDaneError, PodatkiError
from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.terminarz import model as terminarz_model
from eliczydlo.uslugi import cit as uslugi_cit
from eliczydlo.uslugi import dywidenda as uslugi_dywidenda
from eliczydlo.uslugi import ksiegi as uslugi_ksiegi
from eliczydlo.uslugi import rezydencja as uslugi_rezydencja
from eliczydlo.uslugi import skrzynka
from eliczydlo.uslugi import zamkniecie_okresu
from eliczydlo.zlozenia import model as zlozenia_model
from tests.conftest import NIP_TESTOWY, NIP_TESTOWY_SPOLKA, kontekst_testowy
from tests.estonski_pomocnicze import konfiguracja, otworz_baze, plik_konfiguracji, ryczalt_z_podzialem_2027
from tests.web.pomocnicze_ekranow import zasiej_ksiegi


def _otworz(wynik):
    cfg = core_config.wczytaj(sciezka_config=wynik.plik_config)
    polaczenie = db.polacz(wynik.sciezka_bazy)
    polaczenie.row_factory = sqlite3.Row
    return cfg, polaczenie


@pytest.fixture
def spolka(dwa_podmioty_jdg_i_spolka):
    cfg, conn = _otworz(dwa_podmioty_jdg_i_spolka.spolka)
    yield cfg, conn
    conn.close()


@pytest.fixture
def jdg(dwa_podmioty_jdg_i_spolka):
    cfg, conn = _otworz(dwa_podmioty_jdg_i_spolka.jdg)
    yield cfg, conn
    conn.close()


def _dywidenda(cfg, conn, nip=NIP_TESTOWY_SPOLKA, **zmiany):
    dane = dict(
        kontekst=kontekst_testowy("dywidenda", nip=nip),
        rodzaj="dywidenda",
        wspolnik="Wspólnik Pierwszy",
        rok_obrotowy=2026,
        uchwala=date(2027, 6, 30),
        dzien_dywidendy=date(2027, 7, 1),
        kwota=Decimal("10000"),
        data_wyplaty=date(2027, 7, 15),
    )
    dane.update(zmiany)
    return uslugi_dywidenda.zapisz_dywidende(cfg, conn, **dane)


def _wiersze(conn, tabela):
    return conn.execute(f"SELECT * FROM {tabela}").fetchall()


def _odsetki(cfg, conn, **zmiany):
    dane = dict(
        kontekst=kontekst_testowy("odsetki wspolnika", nip=NIP_TESTOWY_SPOLKA),
        wspolnik="Wspólnik Pierwszy",
        kwota=Decimal("5000"),
        data_wyplaty=date(2027, 3, 10),
    )
    dane.update(zmiany)
    return uslugi_dywidenda.zapisz_odsetki_wspolnika(cfg, conn, **dane)


def test_dywidenda_zapisuje_pit_termin_i_wiersz_pit8ar(spolka):
    cfg, conn = spolka

    wynik = _dywidenda(cfg, conn)

    assert wynik.pit == Decimal("1900")
    assert wynik.termin_wplaty == date(2027, 8, 20)
    assert wynik.termin_pit8ar == date(2028, 1, 31)
    assert wynik.wiersz.przychod == Decimal("10000")
    assert wynik.wiersz.podatek == Decimal("1900")

    wiersze = _wiersze(conn, "dywidenda")
    assert len(wiersze) == 1
    assert wiersze[0]["pit_grosze"] == 190000
    assert wiersze[0]["kwota_grosze"] == 1000000
    assert wiersze[0]["termin_wplaty"] == "2027-08-20"
    assert wiersze[0]["data_wyplaty"] == "2027-07-15"


def test_termin_pit8ar_z_wyplaty_w_czerwcu_2026_przesuwa_sie_z_niedzieli(spolka):
    """Wypłata 15.06.2026: PIT-8AR za 2026 r. ma datę ustawową 31.01.2027. Dzień 1.01.2027 to piątek,
    więc 31.01.2027 wypada w niedzielę i termin przechodzi na poniedziałek 1.02.2027 (art. 12 § 5 Ordynacji
    podatkowej). Data ustawowa zostaje w `pit8ar_roczny`, więc przesunięcie robi usługa."""
    cfg, conn = spolka

    wynik = _dywidenda(
        cfg,
        conn,
        rok_obrotowy=2025,
        uchwala=date(2026, 6, 1),
        dzien_dywidendy=date(2026, 6, 2),
        data_wyplaty=date(2026, 6, 15),
    )

    assert terminarz_model.pit8ar_roczny([2026])[0][0] == date(2027, 1, 31)
    assert wynik.termin_pit8ar == date(2027, 2, 1)


def test_dywidenda_uchwalona_przed_koniecem_roku_obrotowego_odmawia_bez_wiersza(spolka):
    cfg, conn = spolka

    with pytest.raises(NieprawidloweDaneError) as blad:
        _dywidenda(cfg, conn, rok_obrotowy=2027, uchwala=date(2027, 6, 30), dzien_dywidendy=date(2027, 7, 1))

    assert blad.value.kod == "dywidenda.uchwala_przed_koncem_roku"
    assert _wiersze(conn, "dywidenda") == []


def test_jdg_odmawia_dywidendy_i_nie_zapisuje_wiersza(jdg):
    cfg, conn = jdg

    with pytest.raises(NieprawidloweDaneError) as blad:
        _dywidenda(cfg, conn, nip=NIP_TESTOWY)

    assert blad.value.kod == "place.wspolnik_tylko_spolka"
    assert "nie ma wspólników ani dywidendy" in str(blad.value)
    assert _wiersze(conn, "dywidenda") == []


def test_brak_ksiag_daje_komunikat_zamiast_zgody_na_wyplate(spolka):
    cfg, conn = spolka

    wynik = _dywidenda(cfg, conn)

    assert len(wynik.ostrzezenia) == 1
    assert "art. 233" in wynik.ostrzezenia[0]
    assert "Brak ksiąg za rok 2026" in wynik.ostrzezenia[0]


def test_z_ksiegami_za_rok_bilans_sprawdza_art_233_zamiast_komunikatu_o_braku(spolka):
    cfg, conn = spolka
    zasiej_ksiegi(conn, NIP_TESTOWY_SPOLKA, rok=2026)

    wynik = _dywidenda(cfg, conn)

    assert all("Brak ksiąg" not in tekst for tekst in wynik.ostrzezenia)
    assert wynik.pit == Decimal("1900")


def _pasywa_bilansu(monkeypatch, pasywa: dict[str, str]) -> None:
    """Bilans za rok obrotowy z podanymi pozycjami pasywów (kwoty ręczne), żeby test widział mapowanie A.I-A.VI przez usługę."""
    bilans = SimpleNamespace(
        pasywa=[SimpleNamespace(pozycja=poz, kwota=Decimal(kwota)) for poz, kwota in pasywa.items()]
    )
    monkeypatch.setattr(uslugi_dywidenda.ksiegi_sprawozdanie, "sporzadz", lambda _conn, *, okres: bilans)


def test_strata_ponad_prog_daje_ostrzezenie_art_233_z_reczne_policzonymi_kwotami(spolka, monkeypatch):
    cfg, conn = spolka
    zasiej_ksiegi(conn, NIP_TESTOWY_SPOLKA, rok=2026)
    # Zapasowy 1 000 + rezerwowy 500 = 1 500. Połowa zakładowego 10 000 / 2 = 5 000. Próg 6 500.
    # Zysk z lat -2 000 (A.V) + wynik netto -6 000 (A.VI) = strata 8 000, czyli ponad próg.
    _pasywa_bilansu(monkeypatch, {"A.I": "10000", "A.II": "1000", "A.IV": "500", "A.V": "-2000", "A.VI": "-6000"})

    wynik = _dywidenda(cfg, conn)

    assert wynik.ostrzezenia == (
        "Strata w bilansie (8000.00 zł) przewyższa kapitał zapasowy i rezerwowy (1500.00 zł) oraz połowę "
        "kapitału zakładowego (5000.00 zł). Zarząd jest obowiązany niezwłocznie zwołać zgromadzenie wspólników "
        "w celu powzięcia uchwały o dalszym istnieniu spółki (KSH art. 233 § 1).",
    )
    assert wynik.pit == Decimal("1900")


def test_strata_rowna_progowi_nie_daje_ostrzezenia(spolka, monkeypatch):
    cfg, conn = spolka
    zasiej_ksiegi(conn, NIP_TESTOWY_SPOLKA, rok=2026)
    # Próg 6 500 (1 500 + 5 000). Strata -2 000 - 4 500 = 6 500 nie przewyższa progu.
    _pasywa_bilansu(monkeypatch, {"A.I": "10000", "A.II": "1000", "A.IV": "500", "A.V": "-2000", "A.VI": "-4500"})

    wynik = _dywidenda(cfg, conn)

    assert wynik.ostrzezenia == ()


def test_bilans_z_zyskiem_nie_daje_ostrzezenia_art_233(spolka, monkeypatch):
    cfg, conn = spolka
    zasiej_ksiegi(conn, NIP_TESTOWY_SPOLKA, rok=2026)
    # Zysk z lat -2 000 + wynik netto 3 000 = zysk 1 000, więc nie ma straty.
    _pasywa_bilansu(monkeypatch, {"A.I": "10000", "A.II": "1000", "A.IV": "500", "A.V": "-2000", "A.VI": "3000"})

    wynik = _dywidenda(cfg, conn)

    assert wynik.ostrzezenia == ()


def test_bez_daty_wyplaty_odmowa_i_nic_nie_zapisuje(spolka):
    cfg, conn = spolka

    with pytest.raises(NieprawidloweDaneError) as blad:
        _dywidenda(cfg, conn, data_wyplaty=None)

    assert blad.value.kod == "dywidenda.brak_daty_wyplaty"
    assert _wiersze(conn, "dywidenda") == []


def test_dzien_dywidendy_spoza_dwoch_miesiecy_odmowa_i_nic_nie_zapisuje(spolka):
    cfg, conn = spolka

    with pytest.raises(NieprawidloweDaneError):
        _dywidenda(cfg, conn, dzien_dywidendy=date(2027, 8, 31), data_wyplaty=date(2027, 9, 1))

    assert _wiersze(conn, "dywidenda") == []


def test_zaliczka_wymaga_podstawy_i_pilnuje_polowy(spolka):
    cfg, conn = spolka
    zaliczka = dict(
        rodzaj="zaliczka",
        dzien_dywidendy=None,
        podstawa_zaliczki=Decimal("20000"),
    )
    wynik = _dywidenda(cfg, conn, kwota=Decimal("10000"), **zaliczka)
    assert wynik.pit == Decimal("1900")
    assert wynik.rodzaj == "zaliczka"

    with pytest.raises(NieprawidloweDaneError) as blad:
        _dywidenda(cfg, conn, kwota=Decimal("10000.01"), **zaliczka)
    assert blad.value.kod == "dywidenda.zaliczka_limit"
    assert len(_wiersze(conn, "dywidenda")) == 1


def test_zaliczki_dwoch_wspolnikow_nie_przekrocza_polowy_zysku(spolka):
    """Zysk (podstawa) 20 000 zł, połowa 10 000 zł. Zaliczka 10 000 zł dla pierwszego wspólnika i
    druga 10 000 zł dla drugiego dawałyby 100 % zysku: druga odmawia bez wiersza, suma zostaje 10 000 zł."""
    cfg, conn = spolka
    zaliczka = dict(rodzaj="zaliczka", dzien_dywidendy=None, podstawa_zaliczki=Decimal("20000"))
    _dywidenda(cfg, conn, kwota=Decimal("10000"), **zaliczka)

    with pytest.raises(NieprawidloweDaneError) as blad:
        _dywidenda(cfg, conn, wspolnik="Wspólnik Drugi", kwota=Decimal("10000"), **zaliczka)

    assert blad.value.kod == "dywidenda.zaliczka_limit"
    assert [w["kwota_grosze"] for w in _wiersze(conn, "dywidenda")] == [1_000_000]


def test_pit_od_dywidendy_zaokragla_podstawe_do_zlotych_przed_stawka(spolka):
    """Wypłata 1 002,63 zł: podstawa 1 003 zł (art. 63 § 1 OP), PIT 1 003 × 19 % = 190,57 zł, czyli 191 zł.
    Bez zaokrąglenia podstawy 1 002,63 × 19 % = 190,4997 zł, czyli 190 zł."""
    cfg, conn = spolka

    wynik = _dywidenda(cfg, conn, kwota=Decimal("1002.63"))

    assert wynik.wiersz.przychod == Decimal("1003")
    assert wynik.pit == Decimal("191")
    assert _wiersze(conn, "dywidenda")[0]["pit_grosze"] == 19100


def test_spolka_na_ryczalcie_bez_podzialu_odmawia_dywidendy(spolka):
    """Na ryczałcie od dochodów spółek pomniejszenie PIT (art. 30a ust. 19) wymaga podziału z uchwały
    i udziału wspólnika; bez nich program nie liczy PIT i odmawia bez zapisu."""
    cfg, conn = spolka
    uslugi_cit.ustal_profil(
        conn,
        kontekst=kontekst_testowy("kartoteka CIT ryczałt", nip=NIP_TESTOWY_SPOLKA),
        obowiazuje_od=date(2027, 1, 1),
        status_podatnika="ryczalt",
        czestotliwosc_zaliczek="miesieczna",
        podstawa="uchwała ZW nr 4/2027 — wybór ryczałtu od dochodów spółek",
    )

    with pytest.raises(NieprawidloweDaneError) as blad:
        _dywidenda(cfg, conn)

    assert blad.value.kod == "dywidenda.ryczalt_brak_podzialu"
    assert _wiersze(conn, "dywidenda") == []


def test_odsetki_od_pozyczki_wspolnika_19_procent_przy_wyplacie(spolka):
    cfg, conn = spolka

    wynik = uslugi_dywidenda.zapisz_odsetki_wspolnika(
        cfg,
        conn,
        kontekst=kontekst_testowy("odsetki wspólnika", nip=NIP_TESTOWY_SPOLKA),
        wspolnik="Wspólnik Pierwszy",
        kwota=Decimal("5000"),
        data_wyplaty=date(2027, 3, 10),
    )

    assert wynik.pit == Decimal("950")
    assert wynik.termin_wplaty == date(2027, 4, 20)
    assert wynik.termin_pit8ar == date(2028, 1, 31)

    wiersze = _wiersze(conn, "odsetki_wspolnika")
    assert len(wiersze) == 1
    assert wiersze[0]["pit_grosze"] == 95000


def test_odsetki_osoby_prawnej_odmawiaja_przed_zapisem(spolka):
    # Odsetki 100 000 zł od pożyczki dla wspólnika będącego spółką z DE. Stawka 19 % dałaby 19 000 zł, ale odbiorca
    # płaci 20 % z CIT (art. 21 ust. 1 pkt 1 CIT): 100 000 × 20 % = 20 000 zł. Program tej kwoty nie liczy, więc odmawia
    # przed zapisem i wiersz nie powstaje.
    cfg, conn = spolka
    uslugi_rezydencja.ustaw(
        cfg,
        conn,
        kontekst=kontekst_testowy("rezydencja", nip=NIP_TESTOWY_SPOLKA),
        odbiorca="Wspólnik Pierwszy",
        osoba="prawna",
        kraj="DE",
        cert_data=date(2027, 1, 1),
        cert_wazny_do=date(2027, 12, 31),
    )

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_dywidenda.zapisz_odsetki_wspolnika(
            cfg,
            conn,
            kontekst=kontekst_testowy("odsetki wspólnika", nip=NIP_TESTOWY_SPOLKA),
            wspolnik="Wspólnik Pierwszy",
            kwota=Decimal("100000"),
            data_wyplaty=date(2027, 3, 10),
        )

    assert blad.value.kod == "dywidenda.odsetki_osoba_prawna"
    assert _wiersze(conn, "odsetki_wspolnika") == []


def test_dywidenda_osoby_prawnej_odmawia_przed_zapisem(spolka):
    # Dywidenda 10 000 zł dla spółki z DE. Stawka 19 % z PIT dałaby 1 900 zł, ale podatek od dywidendy osoby
    # prawnej to CIT (art. 22 ust. 1 CIT), więc program odmawia przed zapisem i wiersz PIT-8AR nie powstaje.
    cfg, conn = spolka
    uslugi_rezydencja.ustaw(
        cfg,
        conn,
        kontekst=kontekst_testowy("rezydencja", nip=NIP_TESTOWY_SPOLKA),
        odbiorca="Wspólnik Pierwszy",
        osoba="prawna",
        kraj="DE",
        cert_data=date(2027, 1, 1),
        cert_wazny_do=date(2027, 12, 31),
    )

    with pytest.raises(NieprawidloweDaneError) as blad:
        _dywidenda(cfg, conn)

    assert blad.value.kod == "dywidenda.osoba_prawna"
    assert _wiersze(conn, "dywidenda") == []


def test_osoba_prawna_nie_przejmuje_wyplaty_rozliczonej_z_pit(spolka):
    # Dywidenda 10 000 zł zapisana bez rezydencji idzie z PIT 1 900 zł. Wpisanie wspólnika jako osoby prawnej
    # przypisałoby mu tę wypłatę przy uzupełnieniu, więc program odmawia i rezydencja nie zapisuje się.
    cfg, conn = spolka
    _dywidenda(cfg, conn)

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_rezydencja.ustaw(
            cfg,
            conn,
            kontekst=kontekst_testowy("rezydencja", nip=NIP_TESTOWY_SPOLKA),
            odbiorca="Wspólnik Pierwszy",
            osoba="prawna",
            kraj="DE",
            cert_data=date(2027, 1, 1),
            cert_wazny_do=date(2027, 12, 31),
        )

    assert blad.value.kod == "rezydencja.osoba_prawna_wyplaty_z_pit"
    assert _wiersze(conn, "rezydencja_odbiorcy") == []


def test_odsetki_osoby_fizycznej_nierezydenta_nadal_19_procent(spolka):
    # Ręcznie: 100 000 zł × 19 % = 19 000 zł. Osoba fizyczna z DE płaci PIT 19 % (art. 30a ust. 1 pkt 1 PIT).
    cfg, conn = spolka
    uslugi_rezydencja.ustaw(
        cfg,
        conn,
        kontekst=kontekst_testowy("rezydencja", nip=NIP_TESTOWY_SPOLKA),
        odbiorca="Wspólnik Pierwszy",
        osoba="fizyczna",
        kraj="DE",
    )

    wynik = uslugi_dywidenda.zapisz_odsetki_wspolnika(
        cfg,
        conn,
        kontekst=kontekst_testowy("odsetki wspólnika", nip=NIP_TESTOWY_SPOLKA),
        wspolnik="Wspólnik Pierwszy",
        kwota=Decimal("100000"),
        data_wyplaty=date(2027, 3, 10),
    )

    assert wynik.pit == Decimal("19000")
    assert _wiersze(conn, "odsetki_wspolnika")[0]["pit_grosze"] == 1900000


def _cofnij(cfg, conn, dywidenda_id):
    uslugi_dywidenda.usun_wpis(
        cfg,
        conn,
        kontekst=kontekst_testowy("cofnij", nip=NIP_TESTOWY_SPOLKA),
        tabela="dywidenda",
        wpis_id=dywidenda_id,
    )


def test_cofniecie_usuwa_wplate_z_pit8ar_i_zapisuje_pelny_stan_w_dzienniku(spolka):
    """Dywidenda 10 000 zł, wypłata 15.07.2027: PIT 19 % = 1 900 zł, czyli 190 000 gr. Po cofnięciu wiersza nie ma,
    wypłat 2027 też nie ma (PIT-8AR i IFT-1R je czytają), a dziennik niesie stan przed cofnięciem."""
    cfg, conn = spolka
    wynik = _dywidenda(cfg, conn)

    _cofnij(cfg, conn, wynik.id)

    assert _wiersze(conn, "dywidenda") == []
    assert uslugi_dywidenda.wyplaty_wspolnikow(cfg, conn, 2027) == ()
    (wpis,) = conn.execute(
        "SELECT encja_id, dane_przed, dane_po FROM dziennik_zdarzen WHERE operacja = 'wyplata_wspolnika_usuniecie'"
    ).fetchall()
    assert wpis["encja_id"] == wynik.id
    assert wpis["dane_po"] is None
    przed = json.loads(wpis["dane_przed"])
    assert (przed["kwota_grosze"], przed["pit_grosze"], przed["data_wyplaty"]) == (1000000, 190000, "2027-07-15")


@pytest.mark.parametrize("rodzaj", ["PIT-8AR", "IFT-1R"])
def test_cofniecie_odmawia_gdy_wyplata_jest_w_zlozonej_deklaracji_za_rok_wyplaty(spolka, rodzaj):
    """Wypłata 15.07.2027 wchodzi do PIT-8AR i IFT-1R za 2027 r. Gdy któraś z nich za 2027 jest złożona, wpis zostaje
    i dziennik nie dostaje cofnięcia."""
    cfg, conn = spolka
    wynik = _dywidenda(cfg, conn)
    zlozenia_model.zapisz(conn, kanal="inny", rodzaj=rodzaj, okres="2027", zlozono="2028-01-20", status="przyjete")

    with pytest.raises(PodatkiError, match=f"złożonego {rodzaj} za 2027"):
        _cofnij(cfg, conn, wynik.id)

    assert len(_wiersze(conn, "dywidenda")) == 1
    assert conn.execute(
        "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'wyplata_wspolnika_usuniecie'"
    ).fetchone()[0] == 0


def test_zlozenie_za_inny_rok_nie_blokuje_cofniecia(spolka):
    """PIT-8AR za 2026 r. nie obejmuje wypłaty z 15.07.2027, więc cofnięcie przechodzi."""
    cfg, conn = spolka
    wynik = _dywidenda(cfg, conn)
    zlozenia_model.zapisz(conn, kanal="inny", rodzaj="PIT-8AR", okres="2026", zlozono="2027-02-20", status="przyjete")

    _cofnij(cfg, conn, wynik.id)

    assert _wiersze(conn, "dywidenda") == []


def test_cofniecie_nieistniejacej_dywidendy_odmawia(spolka):
    cfg, conn = spolka

    with pytest.raises(NieprawidloweDaneError, match="Brak dywidendy nr 99"):
        _cofnij(cfg, conn, 99)


def test_jdg_odmawia_odsetek_od_pozyczki_wspolnika(jdg):
    cfg, conn = jdg

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_dywidenda.zapisz_odsetki_wspolnika(
            cfg,
            conn,
            kontekst=kontekst_testowy("odsetki wspólnika", nip=NIP_TESTOWY),
            wspolnik="Wspólnik Pierwszy",
            kwota=Decimal("5000"),
            data_wyplaty=date(2027, 3, 10),
        )

    assert blad.value.kod == "place.wspolnik_tylko_spolka"
    assert _wiersze(conn, "odsetki_wspolnika") == []


def test_odsetki_bez_daty_wyplaty_odmawiaja(spolka):
    cfg, conn = spolka

    with pytest.raises(NieprawidloweDaneError):
        uslugi_dywidenda.zapisz_odsetki_wspolnika(
            cfg,
            conn,
            kontekst=kontekst_testowy("odsetki wspólnika", nip=NIP_TESTOWY_SPOLKA),
            wspolnik="Wspólnik Pierwszy",
            kwota=Decimal("5000"),
            data_wyplaty=None,
        )
    assert _wiersze(conn, "odsetki_wspolnika") == []


def test_ta_sama_wyplata_drugi_raz_odmawia_bez_drugiego_wiersza(spolka):
    """Ten sam wspólnik, dzień wypłaty 15.07.2027 i kwota 10 000 zł. Drugi wpis dałby drugie 1 900 zł PIT."""
    cfg, conn = spolka
    _dywidenda(cfg, conn)

    with pytest.raises(NieprawidloweDaneError) as blad:
        _dywidenda(cfg, conn)

    assert blad.value.kod == "dywidenda.duplikat"
    assert len(_wiersze(conn, "dywidenda")) == 1


def test_ta_sama_odsetki_drugi_raz_odmawia_bez_drugiego_wiersza(spolka):
    cfg, conn = spolka
    _odsetki(cfg, conn)

    with pytest.raises(NieprawidloweDaneError) as blad:
        _odsetki(cfg, conn)

    assert blad.value.kod == "dywidenda.duplikat"
    assert len(_wiersze(conn, "odsetki_wspolnika")) == 1


def test_lista_wyplat_roku_pokazuje_numery_do_usuniecia(spolka):
    """Odsetki 5 000 zł, wypłata 10.03.2027, PIT 950 zł, wpłata do 20.04.2027. Dywidenda 10 000 zł, wypłata
    15.07.2027, PIT 1 900 zł, wpłata do 20.08.2027. Lista idzie po dacie wypłaty, a rok 2026 jest pusty."""
    cfg, conn = spolka
    _odsetki(cfg, conn)
    _dywidenda(cfg, conn)

    wpisy = uslugi_dywidenda.wpisy_wspolnikow(cfg, conn, rok=2027)

    assert [(w.tabela, w.rodzaj, w.kwota, w.pit, w.termin_wplaty) for w in wpisy] == [
        ("odsetki", "odsetki", Decimal("5000"), Decimal("950"), date(2027, 4, 20)),
        ("dywidenda", "dywidenda", Decimal("10000"), Decimal("1900"), date(2027, 8, 20)),
    ]
    assert uslugi_dywidenda.wpisy_wspolnikow(cfg, conn, rok=2026) == ()


def test_usuniecie_wpisu_zostawia_slad_w_dzienniku(spolka):
    cfg, conn = spolka
    wynik = _dywidenda(cfg, conn)

    usuniety = uslugi_dywidenda.usun_wpis(
        cfg, conn, kontekst=kontekst_testowy("usunięcie wpisu", nip=NIP_TESTOWY_SPOLKA),
        tabela="dywidenda", wpis_id=wynik.id,
    )

    assert usuniety.kwota == Decimal("10000")
    assert _wiersze(conn, "dywidenda") == []
    slad = conn.execute(
        "SELECT dane_przed FROM dziennik_zdarzen WHERE operacja = 'wyplata_wspolnika_usuniecie'"
    ).fetchall()
    assert len(slad) == 1
    assert json.loads(slad[0][0])["pit"] == "1900"


def test_usuniecie_w_zamknietym_miesiacu_odmawia_i_wpis_zostaje(spolka, monkeypatch):
    cfg, conn = spolka
    wynik = _dywidenda(cfg, conn)
    monkeypatch.setattr(
        zamkniecie_okresu, "czy_miesiac_zamkniety", lambda cfg, conn, miesiac: miesiac == "2027-07"
    )

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_dywidenda.usun_wpis(
            cfg, conn, kontekst=kontekst_testowy("usunięcie wpisu", nip=NIP_TESTOWY_SPOLKA),
            tabela="dywidenda", wpis_id=wynik.id,
        )

    assert blad.value.kod == "dywidenda.okres_zamkniety"
    assert "otwarciu okresu" not in str(blad.value)
    assert len(_wiersze(conn, "dywidenda")) == 1


@pytest.mark.parametrize("rodzaj", ["PIT-8AR", "IFT-1R"])
def test_zapis_dywidendy_w_zlozonej_deklaracji_odmawia_przed_wpisem(spolka, rodzaj):
    """Wypłata 15.07.2027 wchodzi do PIT-8AR i IFT-1R za 2027 r. Złożona deklaracja odmawia przed zapisem,
    tak jak cofnięcie: wiersza nie ma."""
    cfg, conn = spolka
    zlozenia_model.zapisz(conn, kanal="inny", rodzaj=rodzaj, okres="2027", zlozono="2028-01-20", status="przyjete")

    with pytest.raises(PodatkiError) as blad:
        _dywidenda(cfg, conn)

    assert blad.value.kod == "dywidenda.zlozona_deklaracja"
    assert _wiersze(conn, "dywidenda") == []


def test_zapis_odsetek_w_zlozonym_pit8ar_odmawia_przed_wpisem(spolka):
    cfg, conn = spolka
    zlozenia_model.zapisz(conn, kanal="inny", rodzaj="PIT-8AR", okres="2027", zlozono="2028-01-20", status="przyjete")

    with pytest.raises(PodatkiError) as blad:
        _odsetki(cfg, conn)

    assert blad.value.kod == "dywidenda.zlozona_deklaracja"
    assert _wiersze(conn, "odsetki_wspolnika") == []


def test_zapis_w_zamknietym_miesiacu_odmawia_dla_dywidendy_i_odsetek(spolka, monkeypatch):
    cfg, conn = spolka
    monkeypatch.setattr(zamkniecie_okresu, "czy_miesiac_zamkniety", lambda cfg, conn, miesiac: True)

    with pytest.raises(NieprawidloweDaneError) as blad:
        _dywidenda(cfg, conn)
    assert blad.value.kod == "dywidenda.okres_zamkniety"
    assert "otwarciu okresu" not in str(blad.value)

    with pytest.raises(NieprawidloweDaneError) as blad:
        _odsetki(cfg, conn)
    assert blad.value.kod == "dywidenda.okres_zamkniety"

    assert _wiersze(conn, "dywidenda") == []
    assert _wiersze(conn, "odsetki_wspolnika") == []


def test_wplata_od_wyplaty_dywidendy_jest_w_skrzynce_do_terminu(spolka):
    cfg, conn = spolka
    _dywidenda(cfg, conn)

    pozycje = skrzynka._pozycje_wplat_wspolnikow(cfg, conn, date(2027, 7, 20))

    assert len(pozycje) == 1
    assert pozycje[0].termin == date(2027, 8, 20)
    assert pozycje[0].kategoria == "Terminy"
    assert "1900.00 zł" in pozycje[0].zdanie
    assert skrzynka._pozycje_wplat_wspolnikow(cfg, conn, date(2027, 8, 21)) == ()


def test_bez_polityki_rachunkowosci_wyplata_idzie_a_ostrzezenie_mowi_co_nie_sprawdzono(spolka):
    """Okres za 2026 istnieje, ale nie ma polityki rachunkowości, więc bilansu nie da się wyliczyć i KSH art. 233
    nie jest sprawdzony. To ostrzeżenie, a nie blokada: wpis, PIT 1 900 zł i termin zostają."""
    cfg, conn = spolka
    uslugi_ksiegi.otworz_okres_obrotowy(
        conn, kontekst=kontekst_testowy("okres", nip=NIP_TESTOWY_SPOLKA), nazwa="2026",
        data_od=date(2026, 1, 1), data_do=date(2026, 12, 31),
    )

    wynik = _dywidenda(cfg, conn)

    assert wynik.pit == Decimal("1900")
    assert len(_wiersze(conn, "dywidenda")) == 1
    assert len(wynik.ostrzezenia) == 1
    assert "nie zostało sprawdzone z bilansu" in wynik.ostrzezenia[0]


def test_wyplata_dywidendy_nie_wywraca_skrzynki_i_pokazuje_wplate(spolka):
    """Źródło „Wypłaty wspólników” ma wagę „Średni”, jak pozostałe źródła skrzynki. Z wagą „Średnia” sortowanie
    całej skrzynki rzucało KeyError po zapisie dywidendy, a skrzynka wywracała się w całości. Ręcznie: PIT 1 900 zł,
    wpłata do 20.08.2027, więc 20.07.2027 pozycja jest na liście, a źródło nie ma błędu."""
    cfg, conn = spolka
    wynik = _dywidenda(cfg, conn)

    skrzynka_dnia = skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=date(2027, 7, 20))

    assert "Wypłaty wspólników" not in {nazwa for nazwa, _ in skrzynka_dnia.bledy_zrodel}, skrzynka_dnia.bledy_zrodel
    pozycje = [p for p in skrzynka_dnia.pozycje if p.identyfikator == f"wspolnicy:wplata:dywidenda:{wynik.id}"]
    assert len(pozycje) == 1
    assert pozycje[0].termin == date(2027, 8, 20)
    assert "1900.00 zł" in pozycje[0].zdanie


def test_dwie_wyplaty_dywidendy_tego_samego_dnia_i_kwoty_z_roznych_lat_obrotowych_przechodza(spolka):
    """Duplikat dywidendy to ta sama wypłata: wspólnik, dzień, kwota, uchwała, rok obrotowy i podział. Dwie
    wypłaty 10 000 zł tego samego dnia za różne lata obrotowe to dwie legalne wypłaty: po 1 900 zł PIT każda."""
    cfg, conn = spolka
    _dywidenda(cfg, conn)

    _dywidenda(cfg, conn, rok_obrotowy=2025)

    wiersze = sorted((w["rok_obrotowy"], w["pit_grosze"]) for w in _wiersze(conn, "dywidenda"))
    assert wiersze == [(2025, 190000), (2026, 190000)]


def test_druga_wyplata_odsetek_potwierdzona_przechodzi_a_bez_potwierdzenia_odmawia(spolka):
    """Odsetki 5 000 zł, wypłata 10.03.2027, PIT 950 zł. Druga taka sama wypłata bez potwierdzenia to odmowa bez
    wiersza. Z potwierdzeniem `druga_wyplata=True` idzie, i wtedy są dwa wiersze po 950 zł."""
    cfg, conn = spolka
    _odsetki(cfg, conn)

    with pytest.raises(NieprawidloweDaneError) as blad:
        _odsetki(cfg, conn)
    assert blad.value.kod == "dywidenda.duplikat"
    assert len(_wiersze(conn, "odsetki_wspolnika")) == 1

    _odsetki(cfg, conn, druga_wyplata=True)

    assert [w["pit_grosze"] for w in _wiersze(conn, "odsetki_wspolnika")] == [95000, 95000]


def test_potwierdzenie_drugiej_wyplaty_odsetek_bez_pierwszej_odmawia(spolka):
    """Potwierdzenie drugiej wypłaty bez wcześniejszej tej samej wypłaty to pomyłka wpisu (inna data albo kwota),
    nie zgoda na zapis: odmowa i zero wierszy."""
    cfg, conn = spolka

    with pytest.raises(NieprawidloweDaneError) as blad:
        _odsetki(cfg, conn, druga_wyplata=True)

    assert blad.value.kod == "dywidenda.druga_bez_pierwszej"
    assert _wiersze(conn, "odsetki_wspolnika") == []


def _wyjscie_z_ryczaltu(conn, *, od=date(2027, 8, 1)):
    uslugi_cit.ustal_profil(
        conn,
        kontekst=kontekst_testowy("wyjście z ryczałtu"),
        obowiazuje_od=od,
        status_podatnika="pozostaly",
        czestotliwosc_zaliczek="miesieczna",
        podstawa="Testowa podstawa: spółka wyszła z ryczałtu",
    )


@pytest.fixture
def spolka_po_ryczalcie(tmp_path):
    plik_konfiguracji(tmp_path)
    conn = otworz_baze(tmp_path)
    yield konfiguracja(tmp_path), conn
    conn.close()


def test_zaliczka_po_wyjsciu_z_ryczaltu_zapisuje_sie_z_pit_19_procent(spolka_po_ryczalcie):
    """Spółka wyszła z ryczałtu 1.08.2027, a w bazie jest podział zysku z ryczałtu z 2026 r. Zaliczka nie ma
    podziału, więc odmowa o źródło zysku jej nie dotyczy. Ręcznie: zaliczka 10 000 zł przy podstawie 20 000 zł,
    PIT 19 % = 1 900 zł, bez pomniejszenia z art. 30a ust. 19 PIT."""
    cfg, conn = spolka_po_ryczalcie
    ryczalt_z_podzialem_2027(conn)
    _wyjscie_z_ryczaltu(conn)

    wynik = uslugi_dywidenda.zapisz_dywidende(
        cfg,
        conn,
        kontekst=kontekst_testowy("zaliczka"),
        rodzaj="zaliczka",
        wspolnik="Wspólnik Pierwszy",
        rok_obrotowy=2026,
        uchwala=date(2027, 6, 30),
        dzien_dywidendy=None,
        kwota=Decimal("10000"),
        data_wyplaty=date(2027, 9, 15),
        podstawa_zaliczki=Decimal("20000"),
    )

    assert wynik.pit == Decimal("1900")
    assert wynik.pomniejszenie == Decimal("0")
    wiersz = _wiersze(conn, "dywidenda")[0]
    assert (wiersz["rodzaj"], wiersz["pit_grosze"], wiersz["podzial_id"]) == ("zaliczka", 190000, None)


def _zasiej_okres(conn, *, nazwa: str, od: date, do: date) -> None:
    uslugi_ksiegi.otworz_okres_obrotowy(
        conn, kontekst=kontekst_testowy("okres", nip=NIP_TESTOWY_SPOLKA), nazwa=nazwa, data_od=od, data_do=do,
    )


def _bilans_wedlug_okresu(monkeypatch, pasywa_dla_konca: dict[date, dict[str, str]]) -> list[date]:
    """Bilans podstawiony według końca okresu, który usługa czyta. Zwraca listę końców okresów, z których czytano."""
    odczytane: list[date] = []

    def sporzadz(_conn, *, okres):
        odczytane.append(okres.data_do)
        pasywa = pasywa_dla_konca[okres.data_do]
        return SimpleNamespace(pasywa=[SimpleNamespace(pozycja=poz, kwota=Decimal(k)) for poz, k in pasywa.items()])

    monkeypatch.setattr(uslugi_dywidenda.ksiegi_sprawozdanie, "sporzadz", sporzadz)
    return odczytane


def test_rok_ktory_skonczyl_sie_przed_uchwala_przechodzi(spolka):
    """Rok obrotowy 1.07.2025 do 30.06.2026 wpisany jako 2026. Uchwała 15.10.2026 jest po jego końcu, więc zapis.
    Ręcznie: dywidenda 10 000 zł, PIT 1 900 zł. Przed poprawką odmawiała, bo porównywała z 31.12.2026."""
    cfg, conn = spolka
    _zasiej_okres(conn, nazwa="2025/2026", od=date(2025, 7, 1), do=date(2026, 6, 30))

    wynik = _dywidenda(
        cfg, conn, rok_obrotowy=2026, uchwala=date(2026, 10, 15), dzien_dywidendy=date(2026, 10, 15),
        data_wyplaty=date(2026, 10, 15),
    )

    assert wynik.pit == Decimal("1900")
    assert wynik.okres_opis == "Rok obrotowy 2026 to okres od 01.07.2025 do 30.06.2026."
    assert [tuple(w) for w in conn.execute("SELECT rok_obrotowy, uchwala_data, pit_grosze FROM dywidenda")] == [
        (2026, "2026-10-15", 190000),
    ]


def test_rok_trwajacy_do_30_06_2027_z_uchwala_w_marcu_odmawia_bez_wiersza(spolka):
    """Pierwszy rok spółki 1.07.2026 do 30.06.2027 wpisany jako 2026. Uchwała 15.03.2027 zapada w trwającym roku,
    więc odmowa. Przed poprawką przechodziła, bo porównywano ją z 31.12.2026."""
    cfg, conn = spolka
    _zasiej_okres(conn, nazwa="2026/2027", od=date(2026, 7, 1), do=date(2027, 6, 30))

    with pytest.raises(NieprawidloweDaneError) as blad:
        _dywidenda(
            cfg, conn, rok_obrotowy=2026, uchwala=date(2027, 3, 15), dzien_dywidendy=date(2027, 3, 15),
            data_wyplaty=date(2027, 3, 15),
        )

    assert blad.value.kod == "dywidenda.uchwala_przed_koncem_roku"
    assert "od 01.07.2026 do 30.06.2027" in str(blad.value)
    assert _wiersze(conn, "dywidenda") == []


def test_pierwszy_rok_spolki_w_dniu_konca_odmawia_a_dzien_po_zapisuje(spolka):
    cfg, conn = spolka
    _zasiej_okres(conn, nazwa="2026/2027", od=date(2026, 7, 1), do=date(2027, 6, 30))

    with pytest.raises(NieprawidloweDaneError) as blad:
        _dywidenda(
            cfg, conn, rok_obrotowy=2026, uchwala=date(2027, 6, 30), dzien_dywidendy=date(2027, 6, 30),
            data_wyplaty=date(2027, 6, 30),
        )
    assert blad.value.kod == "dywidenda.uchwala_przed_koncem_roku"
    assert _wiersze(conn, "dywidenda") == []

    wynik = _dywidenda(
        cfg, conn, rok_obrotowy=2026, uchwala=date(2027, 7, 1), dzien_dywidendy=date(2027, 7, 1),
        data_wyplaty=date(2027, 7, 15),
    )

    assert wynik.pit == Decimal("1900")
    assert wynik.okres_opis == "Rok obrotowy 2026 to okres od 01.07.2026 do 30.06.2027."
    assert [tuple(w) for w in conn.execute("SELECT rok_obrotowy, uchwala_data, pit_grosze FROM dywidenda")] == [
        (2026, "2027-07-01", 190000),
    ]


def test_dwa_okresy_konczace_sie_w_roku_bieraja_ostatni_zakonczony_przed_uchwala(spolka):
    """Zmiana roku obrotowego: 1.07.2025 do 30.06.2026 i 1.07.2026 do 31.12.2026 kończą się w 2026. Uchwała
    15.10.2026 zapada po pierwszym, a przed drugim, więc bierze się pierwszy. Uchwała 15.03.2027 zapada po obu,
    więc drugi."""
    cfg, conn = spolka
    _zasiej_okres(conn, nazwa="2025/2026", od=date(2025, 7, 1), do=date(2026, 6, 30))
    _zasiej_okres(conn, nazwa="2026 po zmianie", od=date(2026, 7, 1), do=date(2026, 12, 31))

    pierwsza = _dywidenda(
        cfg, conn, rok_obrotowy=2026, uchwala=date(2026, 10, 15), dzien_dywidendy=date(2026, 10, 15),
        data_wyplaty=date(2026, 10, 15),
    )
    druga = _dywidenda(
        cfg, conn, rok_obrotowy=2026, uchwala=date(2027, 3, 15), dzien_dywidendy=date(2027, 3, 15),
        data_wyplaty=date(2027, 3, 15),
    )

    assert pierwsza.okres_opis == "Rok obrotowy 2026 to okres od 01.07.2025 do 30.06.2026."
    assert druga.okres_opis == "Rok obrotowy 2026 to okres od 01.07.2026 do 31.12.2026."
    assert [tuple(w) for w in conn.execute("SELECT uchwala_data, pit_grosze FROM dywidenda ORDER BY id")] == [
        ("2026-10-15", 190000),
        ("2027-03-15", 190000),
    ]


def test_dwa_okresy_uchwala_przed_koncem_obu_odmawia_z_pierwszym_okresem(spolka):
    """Uchwała 1.03.2026 nie zapada po końcu żadnego z dwóch okresów kończących się w 2026, więc bierze się pierwszy."""
    cfg, conn = spolka
    _zasiej_okres(conn, nazwa="2025/2026", od=date(2025, 7, 1), do=date(2026, 6, 30))
    _zasiej_okres(conn, nazwa="2026 po zmianie", od=date(2026, 7, 1), do=date(2026, 12, 31))

    with pytest.raises(NieprawidloweDaneError) as blad:
        _dywidenda(
            cfg, conn, rok_obrotowy=2026, uchwala=date(2026, 3, 1), dzien_dywidendy=date(2026, 3, 1),
            data_wyplaty=date(2026, 3, 1),
        )

    assert blad.value.kod == "dywidenda.uchwala_przed_koncem_roku"
    assert "od 01.07.2025 do 30.06.2026" in str(blad.value)
    assert _wiersze(conn, "dywidenda") == []


def test_brak_ksiag_odmawia_z_przyjetym_31_12_a_rok_kalendarzowy_bez_opisu_okresu(spolka):
    cfg, conn = spolka

    with pytest.raises(NieprawidloweDaneError) as blad:
        _dywidenda(cfg, conn, rok_obrotowy=2027, uchwala=date(2027, 6, 30), dzien_dywidendy=date(2027, 7, 1))
    assert "Ksiąg za rok obrotowy 2027 nie ma, więc przyjęto koniec roku 31.12.2027." in str(blad.value)
    assert _wiersze(conn, "dywidenda") == []

    wynik = _dywidenda(cfg, conn)
    assert wynik.okres_opis == ""


def test_zaliczka_w_trakcie_roku_obrotowego_dalej_dozwolona(spolka):
    """Uchwała 15.03.2027 jest przed końcem okresu 1.07.2026 do 30.06.2027. Zaliczka tego nie blokuje: podstawa
    20 000 zł, zaliczka 10 000 zł, PIT 1 900 zł."""
    cfg, conn = spolka
    _zasiej_okres(conn, nazwa="2026/2027", od=date(2026, 7, 1), do=date(2027, 6, 30))

    wynik = _dywidenda(
        cfg, conn, rodzaj="zaliczka", dzien_dywidendy=None, podstawa_zaliczki=Decimal("20000"),
        uchwala=date(2027, 3, 15), data_wyplaty=date(2027, 3, 15),
    )

    assert wynik.pit == Decimal("1900")
    assert wynik.okres_opis == "Rok obrotowy 2026 to okres od 01.07.2026 do 30.06.2027."
    assert [tuple(w) for w in conn.execute("SELECT rodzaj, pit_grosze FROM dywidenda")] == [("zaliczka", 190000)]


def test_ostrzezenie_art_233_czyta_bilans_okresu_za_rok_a_nie_sasiedniego(spolka, monkeypatch):
    """Uchwała 15.10.2026 bierze okres kończący się 30.06.2026. Jego bilans ma stratę 8 000 zł ponad próg 6 500 zł
    (zapasowy 1 000 + rezerwowy 500 + połowa kapitału 5 000), więc ostrzeżenie. Drugi okres, kończący się 31.12.2026,
    ma zysk 1 000 zł i nie ostrzega. Program nie może czytać bilansu z 31.12.2026."""
    cfg, conn = spolka
    _zasiej_okres(conn, nazwa="2025/2026", od=date(2025, 7, 1), do=date(2026, 6, 30))
    _zasiej_okres(conn, nazwa="2026 po zmianie", od=date(2026, 7, 1), do=date(2026, 12, 31))
    odczytane = _bilans_wedlug_okresu(monkeypatch, {
        date(2026, 6, 30): {"A.I": "10000", "A.II": "1000", "A.IV": "500", "A.V": "-2000", "A.VI": "-6000"},
        date(2026, 12, 31): {"A.I": "10000", "A.II": "1000", "A.IV": "500", "A.V": "-2000", "A.VI": "3000"},
    })

    wynik = _dywidenda(
        cfg, conn, rok_obrotowy=2026, uchwala=date(2026, 10, 15), dzien_dywidendy=date(2026, 10, 15),
        data_wyplaty=date(2026, 10, 15),
    )

    assert odczytane == [date(2026, 6, 30)]
    assert len(wynik.ostrzezenia) == 1
    assert "KSH art. 233 § 1" in wynik.ostrzezenia[0]


@pytest.mark.parametrize("pierwszy_rok, drugi_rok", [(2026, 2027), (2027, 2026)])
def test_okres_1_07_2026_do_30_06_2027_wpisany_raz_jako_2026_raz_jako_2027_ma_jeden_limit(
    spolka, pierwszy_rok, drugi_rok
):
    """Jeden okres 1.07.2026 do 30.06.2027, podstawa 20 000 zł, połowa 10 000 zł. Zaliczka 10 000 zł przechodzi,
    a druga 10 000 zł, wpisana pod drugim numerem roku, to odmowa: razem 20 000 zł ponad połowę. Przed poprawką
    sumowano po numerze roku, więc druga przechodziła. Wiersz w bazie jest jeden, w każdej kolejności."""
    cfg, conn = spolka
    _zasiej_okres(conn, nazwa="2026/2027", od=date(2026, 7, 1), do=date(2027, 6, 30))
    zaliczka = dict(
        rodzaj="zaliczka", dzien_dywidendy=None, podstawa_zaliczki=Decimal("20000"), kwota=Decimal("10000"),
        uchwala=date(2027, 3, 15), data_wyplaty=date(2027, 3, 15),
    )
    pierwsza = _dywidenda(cfg, conn, rok_obrotowy=pierwszy_rok, **zaliczka)
    assert pierwsza.okres_opis == f"Rok obrotowy {pierwszy_rok} to okres od 01.07.2026 do 30.06.2027."

    with pytest.raises(NieprawidloweDaneError) as blad:
        _dywidenda(cfg, conn, rok_obrotowy=drugi_rok, wspolnik="Wspólnik Drugi", **zaliczka)

    assert blad.value.kod == "dywidenda.zaliczka_limit"
    assert "od 01.07.2026 do 30.06.2027" in str(blad.value)
    assert [tuple(w) for w in conn.execute("SELECT rok_obrotowy, kwota_grosze FROM dywidenda")] == [
        (pierwszy_rok, 1_000_000),
    ]


def test_ta_sama_dywidenda_wpisana_raz_jako_2026_raz_jako_2027_to_duplikat(spolka):
    """Okres 1.07.2026 do 30.06.2027 kończy się w 2027, więc wypłata z uchwałą 1.07.2027 leży po jego końcu i pasuje
    do obu numerów roku. Ten sam wpis (wspólnik, uchwała, dzień wypłaty 15.07.2027, kwota 10 000 zł) to duplikat.
    Ręcznie: jeden wiersz, PIT 1 900 zł. Przed poprawką rok 2027 nie zgadzał się z 2026, więc drugi wpis przechodził."""
    cfg, conn = spolka
    _zasiej_okres(conn, nazwa="2026/2027", od=date(2026, 7, 1), do=date(2027, 6, 30))
    wyplata = dict(
        uchwala=date(2027, 7, 1), dzien_dywidendy=date(2027, 7, 1), kwota=Decimal("10000"),
        data_wyplaty=date(2027, 7, 15),
    )
    _dywidenda(cfg, conn, rok_obrotowy=2026, **wyplata)

    with pytest.raises(NieprawidloweDaneError) as blad:
        _dywidenda(cfg, conn, rok_obrotowy=2027, **wyplata)

    assert blad.value.kod == "dywidenda.duplikat"
    assert [tuple(w) for w in conn.execute("SELECT rok_obrotowy, pit_grosze FROM dywidenda")] == [(2026, 190000)]


def test_ta_sama_zaliczka_wpisana_raz_jako_2026_raz_jako_2027_to_duplikat(spolka):
    """Podstawa 40 000 zł, połowa 20 000 zł: limit nie blokuje, więc o drugim wpisie decyduje duplikat. Zaliczka
    10 000 zł z tej samej uchwały 15.03.2027 i dnia wypłaty za okres 1.07.2026 do 30.06.2027, raz jako 2026, raz
    jako 2027. Ręcznie: 10 000 + 10 000 = 20 000 zł, równo z połową, więc sam limit by przeszedł."""
    cfg, conn = spolka
    _zasiej_okres(conn, nazwa="2026/2027", od=date(2026, 7, 1), do=date(2027, 6, 30))
    zaliczka = dict(
        rodzaj="zaliczka", dzien_dywidendy=None, podstawa_zaliczki=Decimal("40000"), kwota=Decimal("10000"),
        uchwala=date(2027, 3, 15), data_wyplaty=date(2027, 3, 15),
    )
    _dywidenda(cfg, conn, rok_obrotowy=2026, **zaliczka)

    with pytest.raises(NieprawidloweDaneError) as blad:
        _dywidenda(cfg, conn, rok_obrotowy=2027, **zaliczka)

    assert blad.value.kod == "dywidenda.duplikat"
    assert len(_wiersze(conn, "dywidenda")) == 1


def test_dwa_okresy_konczace_sie_w_2026_maja_osobne_limity_zaliczek(spolka):
    """Okres 1.07.2025 do 30.06.2026 i okres 1.07.2026 do 31.12.2026, podstawa każdego 20 000 zł, połowa 10 000 zł.
    Zaliczka 10 000 zł z uchwałą 1.03.2026 mieści się w pierwszym, zaliczka 10 000 zł z uchwałą 1.10.2026 w drugim:
    przechodzą obie, bo każda ma swój limit. Zaliczka 0,01 zł z uchwałą 2.10.2026 dokłada się do drugiego okresu:
    10 000,01 zł ponad 10 000 zł, to odmowa. Przed poprawką wszystkie trzy liczono razem jako rok 2026."""
    cfg, conn = spolka
    _zasiej_okres(conn, nazwa="2025/2026", od=date(2025, 7, 1), do=date(2026, 6, 30))
    _zasiej_okres(conn, nazwa="2026 po zmianie", od=date(2026, 7, 1), do=date(2026, 12, 31))
    zaliczka = dict(rodzaj="zaliczka", rok_obrotowy=2026, dzien_dywidendy=None, podstawa_zaliczki=Decimal("20000"))

    pierwsza = _dywidenda(
        cfg, conn, kwota=Decimal("10000"), uchwala=date(2026, 3, 1), data_wyplaty=date(2026, 3, 1), **zaliczka
    )
    druga = _dywidenda(
        cfg, conn, kwota=Decimal("10000"), uchwala=date(2026, 10, 1), data_wyplaty=date(2026, 10, 1), **zaliczka
    )

    assert pierwsza.okres_opis == "Rok obrotowy 2026 to okres od 01.07.2025 do 30.06.2026."
    assert druga.okres_opis == "Rok obrotowy 2026 to okres od 01.07.2026 do 31.12.2026."

    with pytest.raises(NieprawidloweDaneError) as blad:
        _dywidenda(
            cfg, conn, kwota=Decimal("0.01"), uchwala=date(2026, 10, 2), data_wyplaty=date(2026, 10, 2), **zaliczka
        )

    assert blad.value.kod == "dywidenda.zaliczka_limit"
    assert "od 01.07.2026 do 31.12.2026" in str(blad.value)
    assert [tuple(w) for w in conn.execute("SELECT uchwala_data, kwota_grosze FROM dywidenda ORDER BY id")] == [
        ("2026-03-01", 1_000_000),
        ("2026-10-01", 1_000_000),
    ]


def test_bez_ksiag_suma_zaliczek_idzie_po_wpisanym_roku(spolka):
    """Bez ksiąg koniec roku to 31.12 wpisanego roku, więc suma idzie po numerze roku. Zaliczka 10 000 zł za 2026
    przechodzi, 0,01 zł więcej za 2026 odmawia (razem 10 000,01 zł, a połowa podstawy 20 000 zł to
    10 000 zł), a 10 000 zł za 2027 przechodzi,
    bo to inny rok. Odmowa nie dopisuje zdania o okresie, bo okresu nie ma."""
    cfg, conn = spolka
    zaliczka = dict(
        rodzaj="zaliczka", dzien_dywidendy=None, podstawa_zaliczki=Decimal("20000"),
        uchwala=date(2026, 3, 1), data_wyplaty=date(2026, 3, 1),
    )
    _dywidenda(cfg, conn, rok_obrotowy=2026, kwota=Decimal("10000"), **zaliczka)

    with pytest.raises(NieprawidloweDaneError) as blad:
        _dywidenda(cfg, conn, rok_obrotowy=2026, kwota=Decimal("0.01"), wspolnik="Wspólnik Drugi", **zaliczka)
    assert blad.value.kod == "dywidenda.zaliczka_limit"
    assert "Okres ksiąg" not in str(blad.value)

    _dywidenda(cfg, conn, rok_obrotowy=2027, kwota=Decimal("10000"), wspolnik="Wspólnik Drugi", **zaliczka)

    assert [tuple(w) for w in conn.execute("SELECT rok_obrotowy, kwota_grosze FROM dywidenda ORDER BY id")] == [
        (2026, 1_000_000),
        (2027, 1_000_000),
    ]


def test_zaliczka_zapisana_przed_okresem_liczy_sie_do_limitu_po_jego_zalozeniu(spolka):
    """Zaliczka 10 000 zł za 2026 z uchwałą 15.03.2027 zapisana, zanim założono okres 1.07.2026 do 30.06.2027: bez
    ksiąg liczy się po roku. Po założeniu okresu wiersz trafia w ten okres (uchwała w nim, rok 2026 zaczyna go).
    Druga zaliczka 10 000 zł za 2027 z tą samą uchwałą to odmowa: razem 20 000 zł, a połowa podstawy 20 000 zł to
    10 000 zł."""
    cfg, conn = spolka
    zaliczka = dict(
        rodzaj="zaliczka", dzien_dywidendy=None, podstawa_zaliczki=Decimal("20000"), kwota=Decimal("10000"),
        uchwala=date(2027, 3, 15), data_wyplaty=date(2027, 3, 15),
    )
    _dywidenda(cfg, conn, rok_obrotowy=2026, **zaliczka)
    _zasiej_okres(conn, nazwa="2026/2027", od=date(2026, 7, 1), do=date(2027, 6, 30))

    with pytest.raises(NieprawidloweDaneError) as blad:
        _dywidenda(cfg, conn, rok_obrotowy=2027, wspolnik="Wspólnik Drugi", **zaliczka)

    assert blad.value.kod == "dywidenda.zaliczka_limit"
    assert "od 01.07.2026 do 30.06.2027" in str(blad.value)
    assert [tuple(w) for w in conn.execute("SELECT rok_obrotowy, kwota_grosze FROM dywidenda")] == [
        (2026, 1_000_000),
    ]


def test_rok_kalendarzowy_limit_zaliczki_bez_zdania_o_okresie(spolka):
    """Okres 1.01.2026 do 31.12.2026 to rok kalendarzowy. Zaliczka 10 000 zł przechodzi, 0,01 zł więcej odmawia,
    a żadna z wiadomości nie dopisuje zdania o okresie. Wynik jak przed zmianą."""
    cfg, conn = spolka
    _zasiej_okres(conn, nazwa="2026", od=date(2026, 1, 1), do=date(2026, 12, 31))
    zaliczka = dict(
        rodzaj="zaliczka", rok_obrotowy=2026, dzien_dywidendy=None, podstawa_zaliczki=Decimal("20000"),
        uchwala=date(2026, 3, 15), data_wyplaty=date(2026, 3, 15),
    )

    wynik = _dywidenda(cfg, conn, kwota=Decimal("10000"), **zaliczka)
    assert wynik.okres_opis == ""

    with pytest.raises(NieprawidloweDaneError) as blad:
        _dywidenda(cfg, conn, kwota=Decimal("0.01"), wspolnik="Wspólnik Drugi", **zaliczka)
    assert blad.value.kod == "dywidenda.zaliczka_limit"
    assert "Okres ksiąg" not in str(blad.value)
    assert [tuple(w) for w in conn.execute("SELECT kwota_grosze FROM dywidenda")] == [(1_000_000,)]
