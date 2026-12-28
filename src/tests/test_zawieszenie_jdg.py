"""Zawieszenie działalności wpisane do CEIDG (`okres_zawieszenia`, migracja 0185).

Oczekiwane wartości liczone ręcznie z przepisów:
- art. 23 ust. 1 ustawy Prawo przedsiębiorców: najkrótsze zawieszenie 30 dni,
  dni liczone włącznie (1.02 do 2.03.2027 to 28 + 2 = 30 dni);
- art. 99 ust. 7a ustawy o VAT: nie ma deklaracji za okresy objęte zawieszeniem
  w całości; art. 99 ust. 7b pkt 4: okres tylko częściowo objęty nadal ją ma;
- art. 22c pkt 5 ustawy o PIT: odpis zakazany od miesiąca następującego po
  miesiącu zawieszenia (zawieszenie od 1.02 zakazuje odpisu od 1.03);
- art. 36a ust. 3 ustawy o systemie ubezpieczeń społecznych: w zawieszeniu brak
  składek i DRA za siebie, więc miesiąc objęty w całości nie ma składki;
- art. 25 ust. 1 ustawy Prawo przedsiębiorców: w zawieszeniu brak sprzedaży.
"""

from __future__ import annotations

import dataclasses
import json
import sqlite3
from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.__main__ import main
from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.bledy import FakturyError, NieprawidloweDaneError, PodatkiError
from eliczydlo.faktury import odtworz as faktury_odtworz
from eliczydlo.faktury import wystaw as faktury_wystaw
from eliczydlo.kpir import model as kpir_model
from eliczydlo.podatki import deklaracja
from eliczydlo.podatki import profil as podatki_profil
from eliczydlo.podatki import rejestr_regul
from eliczydlo.podatki import skladka_roczna, skladki_spoleczne
from eliczydlo.rejestr_vat import model as rv_model
from eliczydlo.rejestr_vat import nabycie
from eliczydlo.uslugi import inicjacja
from eliczydlo.uslugi import zakupy_zagraniczne
from eliczydlo.uslugi import zawieszenie as uslugi_zawieszenie
from eliczydlo.uslugi import zus as uslugi_zus
from tests.conftest import NIP_TESTOWY, kontekst_testowy, oznacz_podmiot, wpis_korekty_sprzedazy
from tests.test_faktury_wystaw import _klient_offline_bez_sesji_ksef, _zbuduj_dane, cfg, conn
from tests.test_rejestr_vat_model import _dodaj_fakture_zakupu
from tests.test_skladki_spoleczne import _baza, _okres
from tests.test_uslugi_rozliczenie_procesy import _zasiej_podmiot
from tests.test_vat_kasowy_korekta_zakupu import _faktura as _faktura_kasowa
from tests.test_vat_kasowy_korekta_zakupu import _xml_korekty, _zakup_kasowy

OD_DZIALALNOSCI = date(2026, 7, 14)


@pytest.fixture
def miesieczny(tmp_path):
    cfg, conn = _zasiej_podmiot(tmp_path, "miesieczna")
    oznacz_podmiot(conn)
    yield cfg, conn
    conn.close()


@pytest.fixture
def kwartalny(tmp_path):
    cfg, conn = _zasiej_podmiot(tmp_path, "kwartalna")
    oznacz_podmiot(conn)
    yield cfg, conn
    conn.close()


def _wpisz(conn, od: str, do: str | None) -> None:
    conn.execute(
        "INSERT INTO okres_zawieszenia (od, do, podstawa) VALUES (?, ?, ?)",
        (od, do, "wniosek CEIDG testowy"),
    )


def test_krs_koniec_pytany_jako_ostatni_dzien_nie_jako_wznowienie(miesieczny):
    """Art. 24 ust. 3 ustawy Prawo przedsiębiorców: skutki trwają do dnia przed wznowieniem, więc pole
    `do` to ostatni dzień zawieszenia. Od 1.07.2026 najdalej 24 miesiące, czyli do 30.06.2028 włącznie.
    Komunikaty mają pytać o ostatni dzień, bo wpisana data wznowienia zawiesza o jeden dzień za długo."""
    _cfg, conn = miesieczny
    uslugi_zawieszenie.sprawdz(conn, date(2026, 7, 1), date(2028, 6, 30), "wpis KRS", "krs")
    with pytest.raises(NieprawidloweDaneError, match="ostatni dzień zawieszenia"):
        uslugi_zawieszenie.sprawdz(conn, date(2026, 7, 1), date(2028, 7, 1), "wpis KRS", "krs")
    with pytest.raises(NieprawidloweDaneError, match="ostatni dzień zawieszenia"):
        uslugi_zawieszenie.sprawdz(conn, date(2026, 7, 1), None, "wpis KRS", "krs")


def test_wznowienie_konczy_bezterminowe_zawieszenie_dniem_przed_wznowieniem(miesieczny, kontekst):
    """Art. 24 ust. 2 ustawy Prawo przedsiębiorców: skutki trwają do dnia przed wznowieniem.
    Zawieszenie bezterminowe od 14.07.2026 wznowione 1.09.2026 kończy się 31.08.2026: 14.07-31.08
    to 18 + 31 = 49 dni, powyżej minimum 30. Wznowienie 20.07.2026 dałoby 6 dni, więc odmowa,
    a najwcześniejsze wznowienie to 13.08.2026 (14.07 + 30 dni). Odmowa nic nie zmienia w bazie."""
    cfg, conn = miesieczny
    _wpisz(conn, "2026-07-14", None)
    zawieszenie_id = conn.execute("SELECT id FROM okres_zawieszenia").fetchone()[0]

    with pytest.raises(NieprawidloweDaneError, match="2026-08-13"):
        uslugi_zawieszenie.wznow(cfg, conn, kontekst, zawieszenie_id, data_wznowienia_tekst="2026-07-20")
    assert conn.execute("SELECT do FROM okres_zawieszenia").fetchone()[0] is None

    uslugi_zawieszenie.wznow(cfg, conn, kontekst, zawieszenie_id, data_wznowienia_tekst="2026-09-01")
    assert conn.execute("SELECT do FROM okres_zawieszenia").fetchone()[0] == "2026-08-31"


def test_baza_odrzuca_nakladanie_okresow(miesieczny):
    _cfg, conn = miesieczny
    _wpisz(conn, "2027-02-01", "2027-03-31")
    with pytest.raises(sqlite3.IntegrityError, match="nakładać"):
        _wpisz(conn, "2027-03-31", "2027-04-30")


def test_baza_odrzuca_okres_krotszy_niz_30_dni(miesieczny):
    _cfg, conn = miesieczny
    # 2.02 do 28.02.2027 to 27 dni (28 - 2 + 1), poniżej minimum z art. 23 ust. 1 i to nie pełny luty.
    with pytest.raises(sqlite3.IntegrityError):
        _wpisz(conn, "2027-02-02", "2027-02-28")


@pytest.mark.parametrize(
    ("od", "do"),
    [("2027-02-01", "2027-02-28"), ("2028-02-01", "2028-02-29")],
)
def test_baza_przyjmuje_caly_luty_krotszy_niz_30_dni(miesieczny, od, do):
    """Art. 23 ust. 3 ustawy Prawo przedsiębiorców: pełny luty ma minimum równe liczbie dni lutego.
    Ręcznie: 28 - 1 + 1 = 28 dni w 2027, 29 - 1 + 1 = 29 dni w 2028 (rok przestępny)."""
    _cfg, conn = miesieczny
    _wpisz(conn, od, do)
    assert conn.execute("SELECT od, do FROM okres_zawieszenia").fetchall() == [(od, do)]


@pytest.mark.parametrize(
    ("od", "do"),
    [("2027-02-01", "2027-02-27"), ("2027-01-15", "2027-02-12")],
)
def test_baza_odrzuca_okres_bez_pelnego_lutego_krotszy_niz_30_dni(miesieczny, od, do):
    """1.02 do 27.02 to 27 dni, a 15.01 do 12.02 to 17 + 12 = 29 dni: żaden nie jest pełnym lutym."""
    _cfg, conn = miesieczny
    with pytest.raises(sqlite3.IntegrityError):
        _wpisz(conn, od, do)


def test_czy_zawieszona_granice_dni(miesieczny):
    _cfg, conn = miesieczny
    _wpisz(conn, "2027-02-01", "2027-03-31")
    assert podatki_profil.czy_zawieszona(conn, date(2027, 1, 31)) is False
    assert podatki_profil.czy_zawieszona(conn, date(2027, 2, 1)) is True
    assert podatki_profil.czy_zawieszona(conn, date(2027, 3, 31)) is True
    assert podatki_profil.czy_zawieszona(conn, date(2027, 4, 1)) is False


def test_zawieszenie_bezterminowe_obejmuje_przyszlosc(miesieczny):
    _cfg, conn = miesieczny
    _wpisz(conn, "2027-05-01", None)
    assert podatki_profil.czy_zawieszona(conn, date(2040, 1, 1)) is True
    assert podatki_profil.czy_zawieszona(conn, date(2027, 4, 30)) is False


def test_caly_okres_wymaga_pokrycia_kazdego_dnia(miesieczny):
    _cfg, conn = miesieczny
    _wpisz(conn, "2027-02-01", "2027-03-31")
    assert podatki_profil.zawieszony_caly_okres(conn, date(2027, 2, 1), date(2027, 3, 31)) is True
    # Styczeń ma dni czynne, więc okres od 1.01 nie jest zawieszony w całości.
    assert podatki_profil.zawieszony_caly_okres(conn, date(2027, 1, 1), date(2027, 3, 31)) is False
    # Luka 1.04 do 2.04 nie jest pokryta.
    assert podatki_profil.zawieszony_caly_okres(conn, date(2027, 3, 1), date(2027, 4, 2)) is False


def test_jpk_v7m_zawieszenie_od_1_02_do_31_03(miesieczny):
    cfg, conn = miesieczny
    _wpisz(conn, "2027-02-01", "2027-03-31")
    dotyczy = lambda okres: podatki_profil.jpk_dotyczy_okresu(cfg, conn, okres, OD_DZIALALNOSCI)
    assert dotyczy("2027-01") is True
    assert dotyczy("2027-02") is False
    assert dotyczy("2027-03") is False
    assert dotyczy("2027-04") is True


def test_jpk_v7m_zawieszenie_od_15_02_do_31_03(miesieczny):
    cfg, conn = miesieczny
    _wpisz(conn, "2027-02-15", "2027-03-31")
    dotyczy = lambda okres: podatki_profil.jpk_dotyczy_okresu(cfg, conn, okres, OD_DZIALALNOSCI)
    # Luty ma dni czynne 1 do 14.02, więc JPK za luty jest.
    assert dotyczy("2027-02") is True
    assert dotyczy("2027-03") is False


def test_jpk_v7k_kwartal_z_dniami_czynnymi_jest(kwartalny):
    cfg, conn = kwartalny
    _wpisz(conn, "2027-02-01", "2027-03-31")
    # Kwartał I ma czynny styczeń, więc JPK_V7K za I kwartał jest, także
    # gdy wołający podaje marzec.
    assert podatki_profil.jpk_dotyczy_okresu(cfg, conn, "2027-03", OD_DZIALALNOSCI) is True
    assert podatki_profil.jpk_dotyczy_okresu(cfg, conn, "2027-02", OD_DZIALALNOSCI) is True


def test_jpk_v7k_kwartal_zawieszony_w_calosci_nie_jest(kwartalny):
    cfg, conn = kwartalny
    _wpisz(conn, "2027-01-01", "2027-03-31")
    assert podatki_profil.jpk_dotyczy_okresu(cfg, conn, "2027-03", OD_DZIALALNOSCI) is False


def test_odpis_zakazany_od_miesiaca_po_miesiacu_zawieszenia(miesieczny):
    _cfg, conn = miesieczny
    _wpisz(conn, "2027-02-01", "2027-03-31")
    # Zawieszenie zaczęło się w lutym: odpis za luty jest, za marzec nie.
    assert podatki_profil.odpis_zawieszony(conn, date(2027, 2, 1)) is False
    assert podatki_profil.odpis_zawieszony(conn, date(2027, 3, 1)) is True
    assert podatki_profil.odpis_zawieszony(conn, date(2027, 4, 1)) is False


def test_odpis_zawieszenie_w_polowie_miesiaca(miesieczny):
    _cfg, conn = miesieczny
    _wpisz(conn, "2027-02-15", "2027-03-31")
    assert podatki_profil.odpis_zawieszony(conn, date(2027, 2, 1)) is False
    assert podatki_profil.odpis_zawieszony(conn, date(2027, 3, 1)) is True


def test_uslugi_odmawia_okresu_krotszego_niz_30_dni(miesieczny):
    cfg, conn = miesieczny
    with pytest.raises(NieprawidloweDaneError, match="29 dni"):
        uslugi_zawieszenie.dodaj(
            cfg,
            conn,
            kontekst_testowy(),
            od_tekst="2027-02-01",
            do_tekst="2027-03-01",
            podstawa="wniosek testowy",
        )
    assert uslugi_zawieszenie.lista(conn) == []


@pytest.mark.parametrize(
    ("od", "do", "trwa"),
    [
        ("2027-02-02", "2027-02-28", "trwa 27 dni"),
        ("2027-02-01", "2027-02-27", "trwa 27 dni"),
        ("2027-01-15", "2027-02-12", "trwa 29 dni"),
    ],
)
def test_uslugi_odmawia_krotszego_okresu_z_cytatem_z_art_23(miesieczny, od, do, trwa):
    cfg, conn = miesieczny
    with pytest.raises(NieprawidloweDaneError, match=trwa) as blad:
        uslugi_zawieszenie.dodaj(
            cfg,
            conn,
            kontekst_testowy(),
            od_tekst=od,
            do_tekst=do,
            podstawa="wniosek testowy",
        )
    assert "„niekrótszy jednak niż 30 dni”" in str(blad.value)
    assert uslugi_zawieszenie.lista(conn) == []


@pytest.mark.parametrize(
    ("od", "do"),
    [("2027-02-01", "2027-02-28"), ("2028-02-01", "2028-02-29")],
)
def test_uslugi_przyjmuje_caly_luty(miesieczny, od, do):
    cfg, conn = miesieczny
    id_nowy = uslugi_zawieszenie.dodaj(
        cfg,
        conn,
        kontekst_testowy(),
        od_tekst=od,
        do_tekst=do,
        podstawa="wniosek testowy",
    )
    assert [(z.id, z.od.isoformat(), z.do.isoformat()) for z in uslugi_zawieszenie.lista(conn)] == [
        (id_nowy, od, do)
    ]


def test_minimum_zawieszenia_idzie_z_rejestru_regul(miesieczny, monkeypatch):
    """Minimum czyta się z rejestru, nie ze stałej. Gdy rejestr podaje 45 dni, 30 dni jest
    odmową, a pełny luty dalej przechodzi, bo art. 23 ust. 3 nie zależy od tej liczby."""
    cfg, conn = miesieczny
    monkeypatch.setattr(
        rejestr_regul,
        "REGULY",
        tuple(
            dataclasses.replace(r, wartosc=Decimal("45"))
            if r.klucz == rejestr_regul.ZAWIESZENIE_MINIMALNY_OKRES_DNI
            else r
            for r in rejestr_regul.REGULY
        ),
    )
    with pytest.raises(NieprawidloweDaneError, match="45 dni"):
        uslugi_zawieszenie.dodaj(
            cfg,
            conn,
            kontekst_testowy(),
            od_tekst="2027-03-01",
            do_tekst="2027-03-30",
            podstawa="wniosek testowy",
        )
    uslugi_zawieszenie.dodaj(
        cfg,
        conn,
        kontekst_testowy(),
        od_tekst="2027-02-01",
        do_tekst="2027-02-28",
        podstawa="wniosek testowy",
    )
    assert [(z.od, z.do) for z in uslugi_zawieszenie.lista(conn)] == [
        (date(2027, 2, 1), date(2027, 2, 28))
    ]


def test_uslugi_przyjmuje_dokladnie_30_dni(miesieczny):
    cfg, conn = miesieczny
    id_nowy = uslugi_zawieszenie.dodaj(
        cfg,
        conn,
        kontekst_testowy(),
        od_tekst="2027-02-01",
        do_tekst="2027-03-02",
        podstawa="wniosek testowy",
    )
    assert [(z.id, z.od, z.do) for z in uslugi_zawieszenie.lista(conn)] == [
        (id_nowy, date(2027, 2, 1), date(2027, 3, 2))
    ]


def test_uslugi_odmawia_nakladania_przed_zapisem(miesieczny):
    cfg, conn = miesieczny
    _wpisz(conn, "2027-02-01", "2027-03-31")
    with pytest.raises(NieprawidloweDaneError, match="nachodzi"):
        uslugi_zawieszenie.dodaj(
            cfg,
            conn,
            kontekst_testowy(),
            od_tekst="2027-03-15",
            do_tekst="2027-04-30",
            podstawa="wniosek testowy",
        )
    assert len(uslugi_zawieszenie.lista(conn)) == 1


def test_uslugi_odmawia_bez_podstawy_i_z_koncem_przed_poczatkiem(miesieczny):
    cfg, conn = miesieczny
    with pytest.raises(NieprawidloweDaneError, match="podstawę"):
        uslugi_zawieszenie.dodaj(
            cfg, conn, kontekst_testowy(), od_tekst="2027-02-01", do_tekst=None, podstawa="  "
        )
    with pytest.raises(NieprawidloweDaneError, match="przed jego początkiem"):
        uslugi_zawieszenie.dodaj(
            cfg,
            conn,
            kontekst_testowy(),
            od_tekst="2027-03-31",
            do_tekst="2027-02-01",
            podstawa="wniosek testowy",
        )


def test_sprzedaz_w_zawieszeniu_odmawia_przed_numerem(conn, cfg):
    """Publiczne `wystaw` z datą sprzedaży w zawieszeniu odmawia przed rezerwacją numeru: FakturyError,
    zero wierszy w `faktura_sprzedazy`, a licznik numeracji nietknięty, bo sprzedaż spoza zawieszenia
    dostaje FV/2026/1. Tryb offline nie dotyka KSeF, więc klient odpowiada tylko na białą listę, a każde
    inne żądanie wywala test. Bez odmowy w `wystaw` faktura poszłaby do numeracji."""
    _wpisz(conn, "2026-08-01", "2026-08-31")
    with _klient_offline_bez_sesji_ksef() as klient:
        with pytest.raises(FakturyError, match="zawieszeniu"):
            faktury_wystaw.wystaw(
                cfg,
                conn,
                zbuduj_dane=_zbuduj_dane,
                rok=2026,
                nabywca_nip="1111111111",
                tryb="offline",
                http=klient,
            )
        assert conn.execute("SELECT COUNT(*) FROM faktura_sprzedazy").fetchone()[0] == 0
        przed_zawieszeniem = faktury_wystaw.wystaw(
            cfg,
            conn,
            zbuduj_dane=lambda numer: dataclasses.replace(_zbuduj_dane(numer), data_sprzedazy=date(2026, 7, 20)),
            rok=2026,
            nabywca_nip="1111111111",
            tryb="offline",
            http=klient,
        )
    assert przed_zawieszeniem.numer == "FV/2026/1"


def test_miesiac_w_zawieszeniu_bez_skladek_pelny_zus(tmp_path):
    """Pełny ZUS z podstawą 5 652 zł w 2026 r. (jak w `test_pelny_zus_2026_kwoty_recznie_i_fp`). Poza zawieszeniem
    odliczenie PIT za lipiec to E 1 103,27 + R 452,16 + W 94,39 + chorobowa 138,47 = 1 788,29 zł. W zawieszonym
    sierpniu składek nie ma, więc 0,00. Bez reguły o zawieszeniu sierpień też dałby 1 788,29 zł."""
    conn, uid = _baza(tmp_path)
    _okres(conn, uid, "05 10 00", podstawa="5652.00", od=date(2026, 1, 1))
    _wpisz(conn, "2026-08-01", "2026-08-31")
    assert skladki_spoleczne.odliczenie_miesiaca(conn, "2026-07").odliczenie_pit == Decimal("1788.29")
    assert skladki_spoleczne.odliczenie_miesiaca(conn, "2026-08").odliczenie_pit == Decimal("0.00")
    conn.close()


def test_skladka_zdrowotna_za_zawieszony_miesiac_jest_zero(miesieczny):
    _cfg, conn = miesieczny
    _wpisz(conn, "2027-02-01", "2027-03-31")
    wynik = deklaracja.skladka_za_miesiac_wg_profilu(conn, "2027-03")
    assert wynik.skladka == Decimal("0")
    assert wynik.dochod_podstawy == Decimal("0")


def test_podstawa_roczna_bez_przychodow_i_kosztow_z_zawieszenia(miesieczny):
    _cfg, conn = miesieczny
    _wpisz(conn, "2027-02-01", "2027-03-31")
    wpisy = [
        # (lp, data, przychod, koszt): poza zawieszeniem tylko styczeń i kwiecień.
        (1, "2027-01-10", "1000.00", "0"),
        (2, "2027-02-10", "500.00", "0"),
        (3, "2027-03-10", "0", "200.00"),
        (4, "2027-04-01", "0", "300.00"),
    ]
    for lp, data, przychod, koszt in wpisy:
        conn.execute(
            "INSERT INTO kpir_wpis (rok, lp, miesiac, data_zdarzenia, kol8_opis, zrodlo_typ,"
            " kol11_razem_przychod, kol16_razem_wydatki)"
            " VALUES (2027, ?, ?, ?, 'Wpis testowy', 'faktura_zakupu', ?, ?)",
            (lp, data[:7], data, przychod, koszt),
        )
    # Przychód 500 w zawieszeniu bez odpowiedzi o metodę kasową (art. 14c PIT) to odmowa:
    # nie wiadomo, czy zostaje w podstawie (art. 81 ust. 2zd pkt 1 ustawy o zdrowotnej).
    with pytest.raises(PodatkiError, match="ustaw-kasowe --id 1 --przychody-kasowe tak|nie"):
        skladka_roczna._przychod_i_koszt_zawieszony(conn, 2027)
    # Odpowiedź „nie”: przychód 500 i koszt 200 z dni zawieszenia wychodzą z podstawy rocznej.
    conn.execute("UPDATE okres_zawieszenia SET przychody_kasowe = 0")
    assert skladka_roczna._przychod_i_koszt_zawieszony(conn, 2027) == (
        Decimal("500.00"),
        Decimal("200"),
    )


def test_cli_dodaje_zawieszenie_i_odmawia_krotkiego(tmp_path, capsys):
    _cfg, conn = _zasiej_podmiot(tmp_path, "miesieczna")
    oznacz_podmiot(conn)
    conn.close()
    assert (
        main(
            [
                "--config", str(tmp_path / "config.toml"), "podatki", "zawieszenie", "dodaj",
                "--od", "2027-02-01", "--do", "2027-03-31", "--podstawa", "wniosek testowy",
            ]
        )
        == 0
    )
    assert "Zapisano zawieszenie nr 1 od 2027-02-01 do 2027-03-31." in capsys.readouterr().out
    assert (
        main(
            [
                "--config", str(tmp_path / "config.toml"), "podatki", "zawieszenie", "dodaj",
                "--od", "2027-04-01", "--do", "2027-04-10", "--podstawa", "wniosek testowy",
            ]
        )
        == 1
    )
    assert "BŁĄD" in capsys.readouterr().out
    assert main(["--config", str(tmp_path / "config.toml"), "podatki", "zawieszenie", "lista"]) == 0
    wyjscie = capsys.readouterr().out
    assert "1: od 2027-02-01 do 2027-03-31, podstawa: wniosek testowy" in wyjscie
    assert "2027-04-01" not in wyjscie


def test_cli_przyjmuje_caly_luty_i_odmawia_krotszego(tmp_path, capsys):
    _cfg, conn = _zasiej_podmiot(tmp_path, "miesieczna")
    oznacz_podmiot(conn)
    conn.close()
    config = str(tmp_path / "config.toml")
    assert (
        main(
            [
                "--config", config, "podatki", "zawieszenie", "dodaj",
                "--od", "2027-02-02", "--do", "2027-02-28", "--podstawa", "wniosek testowy",
            ]
        )
        == 1
    )
    assert "BŁĄD" in capsys.readouterr().out
    assert (
        main(
            [
                "--config", config, "podatki", "zawieszenie", "dodaj",
                "--od", "2027-02-01", "--do", "2027-02-28", "--podstawa", "wniosek testowy",
            ]
        )
        == 0
    )
    assert "Zapisano zawieszenie nr 1 od 2027-02-01 do 2027-02-28." in capsys.readouterr().out


def test_zawieszenie_jdg_bez_konca_przechodzi_w_usludze(miesieczny):
    """Art. 23 ust. 1 ustawy Prawo przedsiębiorców: wpisany do CEIDG zawiesza działalność
    na czas nieokreślony. Okres bez daty końca od 1.02.2027 zapisuje się jako `do` puste
    i obejmuje każdy dzień po początku."""
    cfg, conn = miesieczny
    id_okresu = uslugi_zawieszenie.dodaj(
        cfg,
        conn,
        kontekst_testowy(),
        od_tekst="2027-02-01",
        do_tekst="",
        podstawa="wniosek testowy",
    )
    assert [(z.id, z.od, z.do) for z in uslugi_zawieszenie.lista(conn)] == [
        (id_okresu, date(2027, 2, 1), None)
    ]
    assert podatki_profil.czy_zawieszona(conn, date(2027, 1, 31)) is False
    assert podatki_profil.czy_zawieszona(conn, date(2027, 2, 1)) is True
    assert podatki_profil.czy_zawieszona(conn, date(2040, 1, 1)) is True


def test_zawieszenie_jdg_26_miesiecy_przechodzi_w_usludze(miesieczny):
    """Art. 23 ust. 1 ustawy Prawo przedsiębiorców nie podaje górnej granicy dla CEIDG;
    limit 24 miesięcy z art. 23 ust. 2 dotyczy wpisu do KRS. Ręcznie: od 1.02.2027 do
    31.03.2029 to 26 miesięcy kalendarzowych (luty 2027 do marca 2029 włącznie)."""
    cfg, conn = miesieczny
    uslugi_zawieszenie.dodaj(
        cfg,
        conn,
        kontekst_testowy(),
        od_tekst="2027-02-01",
        do_tekst="2029-03-31",
        podstawa="wniosek testowy",
    )
    assert [(z.od, z.do) for z in uslugi_zawieszenie.lista(conn)] == [
        (date(2027, 2, 1), date(2029, 3, 31))
    ]
    assert podatki_profil.czy_zawieszona(conn, date(2029, 3, 31)) is True
    assert podatki_profil.czy_zawieszona(conn, date(2029, 4, 1)) is False


def test_cli_zawieszenie_bez_konca_zapisuje_sie_jako_odwolanie(tmp_path, capsys):
    _cfg, conn = _zasiej_podmiot(tmp_path, "miesieczna")
    oznacz_podmiot(conn)
    conn.close()
    assert (
        main(
            [
                "--config", str(tmp_path / "config.toml"), "podatki", "zawieszenie", "dodaj",
                "--od", "2027-02-01", "--podstawa", "wniosek testowy",
            ]
        )
        == 0
    )
    assert "Zapisano zawieszenie nr 1 od 2027-02-01 do odwołania." in capsys.readouterr().out
    assert main(["--config", str(tmp_path / "config.toml"), "podatki", "zawieszenie", "lista"]) == 0
    assert "1: od 2027-02-01 do odwołania, podstawa: wniosek testowy" in capsys.readouterr().out


def test_spolka_nie_dostaje_zawieszenia_w_torze_jdg(tmp_path):
    """Spółka nie zawiesza działalności w tym torze: brama KPiR odmawia przed zapisem,
    więc okres 25 miesięcy nie trafia do `okres_zawieszenia`. Limit 24 miesięcy z art. 23
    ust. 2 ustawy Prawo przedsiębiorców (KRS) należy do zawieszenia spółki, którego
    program jeszcze nie prowadzi."""
    inicjacja.zaloz_podmiot(
        tmp_path,
        kontekst=kontekst_testowy("założenie spółki"),
        nip=NIP_TESTOWY,
        nazwa="Testowa sp. z o.o.",
        data_rozpoczecia=date(2026, 1, 1),
        forma_prawna="sp_zoo",
    )
    assert (
        main(
            [
                "--config", str(tmp_path / "config.toml"), "podatki", "zawieszenie", "dodaj",
                "--od", "2027-02-01", "--do", "2029-02-28", "--podstawa", "wniosek testowy",
            ]
        )
        == 1
    )
    conn = db.polacz(core_config.wczytaj(sciezka_config=str(tmp_path / "config.toml")).sciezka("baza_danych"))
    try:
        assert conn.execute("SELECT COUNT(*) FROM okres_zawieszenia").fetchone()[0] == 0
    finally:
        conn.close()


def _umowa_placowa(rodzaj: str, od: date, do: date | None):
    from eliczydlo.place import kartoteka as place_kartoteka

    return place_kartoteka.UmowaPlacowa(
        id=1,
        ubezpieczony_id=1,
        imie="Anna",
        nazwisko="Testowa",
        pesel_zamaskowany="*******0009",
        rodzaj=rodzaj,
        obowiazuje_od=od,
        obowiazuje_do=do,
        wynagradzany=True,
        kod_tytulu="011000",
        kup="podstawowe",
        pit2=False,
        ppk="nie",
        oswiadczenie=None,
        oswiadczenie_data=None,
        zarzad_inny_platnik=None,
        wymiar_etatu="1/1",
        ppk_rezygnacja=None,
        zakres=(),
    )


def test_pracownik_w_okresie_odmawia_zawieszenia(miesieczny, monkeypatch):
    cfg, conn = miesieczny
    from eliczydlo.place import kartoteka as place_kartoteka

    monkeypatch.setattr(
        place_kartoteka,
        "lista_umow",
        lambda _conn: [_umowa_placowa("umowa_o_prace", date(2026, 1, 1), None)],
    )
    with pytest.raises(NieprawidloweDaneError, match="pracownik"):
        uslugi_zawieszenie.dodaj(
            cfg,
            conn,
            kontekst_testowy(),
            od_tekst="2027-02-01",
            do_tekst="2027-03-31",
            podstawa="wniosek testowy",
        )
    assert uslugi_zawieszenie.lista(conn) == []


def test_umowa_zlecenia_nie_blokuje_zawieszenia(miesieczny, monkeypatch):
    cfg, conn = miesieczny
    from eliczydlo.place import kartoteka as place_kartoteka

    monkeypatch.setattr(
        place_kartoteka,
        "lista_umow",
        lambda _conn: [_umowa_placowa("umowa_zlecenia", date(2026, 1, 1), None)],
    )
    id_nowy = uslugi_zawieszenie.dodaj(
        cfg,
        conn,
        kontekst_testowy(),
        od_tekst="2027-02-01",
        do_tekst="2027-03-31",
        podstawa="wniosek testowy",
    )
    assert id_nowy == 1


def _remanent_2026(conn: sqlite3.Connection) -> None:
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0")
    )


def _import_uslug(cfg, conn: sqlite3.Connection, dzien: str, numer: str) -> None:
    """Import usług od dostawcy z UE (art. 28b ustawy o VAT). Wykonanie, wystawienie
    i zapłata tego samego dnia, więc obowiązek i okres VAT to miesiąc `dzien`.
    Kursy podaje się wprost, bo program nie ma dostępu do NBP."""
    zakupy_zagraniczne.dodaj_i_zaksieguj_zakup_zagraniczny(
        cfg,
        conn,
        kontekst=kontekst_testowy(),
        numer_faktury=numer,
        nazwa_dostawcy="Dostawca Alfa Ireland, Limited",
        kraj_dostawcy="IE",
        nr_vat_dostawcy="IE1234567FA",
        adres_dostawcy="Testowa 1, Dublin",
        odliczenie="pelne",
        data_wystawienia=dzien,
        data_wykonania=dzien,
        data_zaplaty=dzien,
        waluta="EUR",
        kwota_netto="1000.00",
        stawka_vat="23",
        kurs_nbp="4,3000",
        tabela_nbp="233/A/NBP/2026",
        potwierdzam_art_28b=True,
        kurs_vat="4,2000",
        tabela_vat="232/A/NBP/2026",
    )


def test_jpk_zawieszony_miesiac_z_importem_uslug_jest_art_99_ust_7b_pkt_3(miesieczny):
    """Import usług w zawieszonym miesiącu znosi zwolnienie z art. 99 ust. 7a, więc
    JPK_V7M za ten miesiąc się składa. Miesiąc bez takiego zapisu zostaje bez JPK."""
    cfg, conn = miesieczny
    _wpisz(conn, "2026-08-01", "2026-09-30")
    _remanent_2026(conn)
    dotyczy = lambda okres: podatki_profil.jpk_dotyczy_okresu(cfg, conn, okres, OD_DZIALALNOSCI)
    assert dotyczy("2026-08") is False

    _import_uslug(cfg, conn, "2026-08-10", "DA-ZAW-1")

    # Okres VAT importu to 08.2026 (dzień obowiązku, art. 19a), a wrzesień nic nie ma.
    assert [tuple(w) for w in conn.execute("SELECT okres FROM rejestr_vat_import_uslug").fetchall()] == [("2026-08",)]
    assert dotyczy("2026-08") is True
    assert dotyczy("2026-09") is False


def test_wnt_w_zawieszonym_miesiacu_jest_art_99_ust_7b_pkt_2(miesieczny):
    """WNT z rejestru nabyć znosi zwolnienie z art. 99 ust. 7a (pkt 2), więc JPK_V7M za
    zawieszony miesiąc się składa. Liczy się wiersz w tym miesiącu, a nie w sąsiednim.
    Kwota 1000 EUR po kursie 4,30 to 4300,00 zł netto (art. 31a ust. 1 ustawy o VAT)."""
    cfg, conn = miesieczny
    _wpisz(conn, "2026-08-01", "2026-09-30")
    dotyczy = lambda okres: podatki_profil.jpk_dotyczy_okresu(cfg, conn, okres, OD_DZIALALNOSCI)
    assert dotyczy("2026-08") is False

    nabycie.zapisz_wnt(
        conn,
        dowod="DE-FV/2026/8",
        nazwa_dostawcy="Muster GmbH",
        kraj_dostawcy="DE",
        nr_vat_dostawcy="DE123456789",
        data_dostawy=date(2026, 8, 10),
        data_wystawienia=date(2026, 8, 10),
        waluta="EUR",
        kwota=Decimal("1000"),
        stawka_vat="23",
        prawo_do_odliczenia="pelne",
        kurs=Decimal("4.30"),
        tabela_nbp="173/A/NBP/2026",
        srodek_trwaly=False,
    )

    assert dotyczy("2026-08") is True
    # Wrzesień nie dostaje WNT z sierpnia, więc zostaje bez JPK.
    assert dotyczy("2026-09") is False


def test_import_w_innym_miesiacu_nie_znosi_zwolnienia_zawieszonego(miesieczny):
    """Import z lipca nie przechodzi na sierpień: zawieszony sierpień nadal bez JPK."""
    cfg, conn = miesieczny
    _wpisz(conn, "2026-08-01", "2026-09-30")
    _remanent_2026(conn)
    _import_uslug(cfg, conn, "2026-07-20", "DA-ZAW-2")

    assert podatki_profil.jpk_dotyczy_okresu(cfg, conn, "2026-07", OD_DZIALALNOSCI) is True
    assert podatki_profil.jpk_dotyczy_okresu(cfg, conn, "2026-08", OD_DZIALALNOSCI) is False


def test_zaplata_kasowa_w_zawieszonym_miesiacu_jest_art_99_ust_7b_pkt_5(miesieczny):
    """Faktura z marca na metodzie kasowej (netto 10 000 zł, VAT 2 300 zł, brutto 12 300 zł, nabywca
    niezarejestrowany), zawieszenie od 1.04 do 30.06.2027. Zapłata całości 20.05.2027 daje podatek należny
    w maju (art. 21 ust. 1 ustawy o VAT), a wtedy okres nie jest zwolniony (art. 99 ust. 7b pkt 5), więc JPK
    za maj się składa. Czerwiec bez zapłaty zostaje bez JPK."""
    cfg, conn = miesieczny
    _wpisz(conn, "2027-04-01", "2027-06-30")
    conn.execute("PRAGMA foreign_keys = OFF")
    conn.execute(
        "INSERT INTO rejestr_vat_sprzedaz (okres, faktura_sprzedazy_id, nr_kontrahenta, nazwa_kontrahenta, "
        "dowod_sprzedazy, data_wystawienia, data_sprzedazy, k_19, k_20, kasowa, nabywca_czynny) "
        "VALUES ('2027-03', 7, 'BRAK', 'Osoba prywatna', 'FV/2027/7', '2027-03-15', '2027-03-15', "
        "'10000.00', '2300.00', 1, 0)"
    )
    conn.execute(
        "INSERT INTO vat_kasowy_zaplata (faktura_sprzedazy_id, data_zaplaty, kwota_brutto) "
        "VALUES (7, '2027-05-20', '12300.00')"
    )
    conn.execute("PRAGMA foreign_keys = ON")
    dotyczy = lambda okres: podatki_profil.jpk_dotyczy_okresu(cfg, conn, okres, OD_DZIALALNOSCI)
    assert dotyczy("2027-05") is True
    assert dotyczy("2027-06") is False


def test_jpk_v7k_kwartal_zawieszony_w_calosci_z_importem_w_kwartale_jest(kwartalny):
    """Przy metodzie kwartalnej okresem jest kwartał: import w listopadzie wystarcza
    dla całego IV kwartału, także dla wołającego, który podaje grudzień."""
    cfg, conn = kwartalny
    _wpisz(conn, "2026-10-01", "2026-12-31")
    _remanent_2026(conn)
    dotyczy = lambda okres: podatki_profil.jpk_dotyczy_okresu(cfg, conn, okres, OD_DZIALALNOSCI)
    assert dotyczy("2026-12") is False

    _import_uslug(cfg, conn, "2026-11-05", "DA-ZAW-K")

    assert dotyczy("2026-12") is True
    assert dotyczy("2026-10") is True


def test_usun_okres_zawieszenia_przywraca_jpk_i_zostawia_wpis(miesieczny):
    cfg, conn = miesieczny
    id_okresu = uslugi_zawieszenie.dodaj(
        cfg,
        conn,
        kontekst_testowy(),
        od_tekst="2026-08-01",
        do_tekst="2026-09-30",
        podstawa="wniosek testowy",
    )
    dotyczy = lambda okres: podatki_profil.jpk_dotyczy_okresu(cfg, conn, okres, OD_DZIALALNOSCI)
    assert dotyczy("2026-08") is False

    uslugi_zawieszenie.usun(cfg, conn, kontekst_testowy(), id_okresu)

    assert uslugi_zawieszenie.lista(conn) == []
    assert dotyczy("2026-08") is True
    assert conn.execute(
        "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'zawieszenie_usuniete'"
    ).fetchone()[0] == 1


def test_usun_nieistniejacy_okres_to_odmowa(miesieczny):
    cfg, conn = miesieczny
    with pytest.raises(NieprawidloweDaneError, match="Nie ma okresu zawieszenia nr 7"):
        uslugi_zawieszenie.usun(cfg, conn, kontekst_testowy(), 7)


def test_zaliczka_w_zawieszeniu_zero_i_po_wznowieniu_narastajaco(miesieczny):
    """Art. 44 ust. 10 i 13 ustawy o PIT: za okres zawieszenia zaliczki nie ma, a po
    wznowieniu zaliczka wynika z podatku narastająco minus wszystkie należne zaliczki
    (art. 44 ust. 3f), więc nadrabia to, czego zawieszony miesiąc nie wniósł.
    Liniowy 19 %, bez składki zdrowotnej do odliczenia (brak wpłat), stawki 2026.
    Ręcznie: lipiec 10 000 zł, 10 000 x 0,19 = 1900,00 zł. Sierpień i wrzesień
    w zawieszeniu, przychód 1 000 zł ujęty w sierpniu (zapłata za sprzedaż sprzed
    zawieszenia): narastająco 11 000 x 0,19 = 2090,00 zł, zaliczka 0. Październik
    przychód 5 000 zł: narastająco 16 000 x 0,19 = 3040,00 zł, zaliczka 3040 - 1900 = 1140,00 zł."""
    cfg, conn = miesieczny
    _wpisz(conn, "2026-08-01", "2026-09-30")
    _remanent_2026(conn)
    for miesiac, dzien, kwota in (
        ("2026-07", "2026-07-20", "10000"),
        ("2026-08", "2026-08-10", "1000"),
        ("2026-10", "2026-10-10", "5000"),
    ):
        kpir_model.zaksieguj_przychod(
            conn,
            rok=2026,
            miesiac=miesiac,
            data_zdarzenia=date.fromisoformat(dzien),
            kraj_kontrahenta="PL",
            nip_kontrahenta="9990001122",
            nazwa_kontrahenta="Kontrahent",
            opis="Faktura",
            kwota_netto=Decimal(kwota),
            nip_pracodawcow=[],
        )

    wrzesien = deklaracja.wylicz_narastajaco(conn, "2026-07", "2026-09")
    pazdziernik = deklaracja.wylicz_narastajaco(conn, "2026-07", "2026-10")

    assert wrzesien.zaliczka_narastajaco == Decimal("2090.00")
    assert wrzesien.zaliczka_biezaca == Decimal("0")
    assert pazdziernik.zaliczka_narastajaco == Decimal("3040.00")
    assert pazdziernik.zaliczki_nalezne_wczesniej == Decimal("1900.00")
    assert pazdziernik.zaliczka_biezaca == Decimal("1140.00")


def test_dra_za_zawieszony_miesiac_odmowa_bez_pliku(miesieczny):
    """Art. 36a ust. 3 ustawy o systemie ubezpieczeń społecznych: w zawieszeniu nie
    opłaca się składek za siebie, więc DRA za zawieszony miesiąc nie powstaje. Program
    odmawia z kodem `zus.zawieszenie` i nie zapisuje pliku KEDU."""
    cfg, conn = miesieczny
    _wpisz(conn, "2026-08-01", "2026-09-30")

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_zus.dra_kedu(cfg, conn, "2026-08", dzis=date(2026, 9, 20))

    assert blad.value.kod == "zus.zawieszenie"
    assert not uslugi_zus.sciezka_pliku(cfg, "2026-08").exists()


def test_rejestr_krs_zapisuje_sie_i_odczytuje_po_wszystkich_migracjach(miesieczny):
    """Po 0213 kolumna `rejestr` istnieje: wpis KRS czyta się z listy, a obcy rejestr odrzuca CHECK."""
    _cfg, conn = miesieczny
    conn.execute(
        "INSERT INTO okres_zawieszenia (od, do, podstawa, rejestr) VALUES (?, ?, ?, 'krs')",
        ("2027-02-01", "2027-03-31", "uchwala wspolnikow"),
    )
    assert [z.rejestr for z in uslugi_zawieszenie.lista(conn)] == ["krs"]
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO okres_zawieszenia (od, do, podstawa, rejestr) VALUES (?, ?, ?, 'inny')",
            ("2027-05-01", "2027-06-30", "zle"),
        )
def test_ustaw_przychody_kasowe_zapisuje_odpowiedz_i_dziennik(miesieczny):
    """Odpowiedź z art. 14c PIT trafia do okresu i do dziennika z poprzednią wartością. Dwie zmiany,
    dwa wpisy: dziennik pokazuje, kiedy odpowiedź się zmieniła."""
    cfg, conn = miesieczny
    id_okresu = uslugi_zawieszenie.dodaj(
        cfg,
        conn,
        kontekst_testowy(),
        od_tekst="2026-08-01",
        do_tekst="2026-09-30",
        podstawa="wniosek testowy",
    )
    assert uslugi_zawieszenie.lista(conn)[0].przychody_kasowe is None

    uslugi_zawieszenie.ustaw_przychody_kasowe(cfg, conn, kontekst_testowy(), id_okresu, kasowe=True)
    assert uslugi_zawieszenie.lista(conn)[0].przychody_kasowe is True

    uslugi_zawieszenie.ustaw_przychody_kasowe(cfg, conn, kontekst_testowy(), id_okresu, kasowe=False)
    assert uslugi_zawieszenie.lista(conn)[0].przychody_kasowe is False
    assert conn.execute(
        "SELECT dane_przed, dane_po FROM dziennik_zdarzen WHERE operacja = 'zawieszenie_przychody_kasowe' ORDER BY id"
    ).fetchall() == [
        ('{"przychody_kasowe": null}', '{"przychody_kasowe": 1}'),
        ('{"przychody_kasowe": 1}', '{"przychody_kasowe": 0}'),
    ]


def test_ustaw_przychody_kasowe_nieistniejacego_okresu_to_odmowa(miesieczny):
    cfg, conn = miesieczny
    with pytest.raises(NieprawidloweDaneError, match="Nie ma okresu zawieszenia nr 7"):
        uslugi_zawieszenie.ustaw_przychody_kasowe(cfg, conn, kontekst_testowy(), 7, kasowe=True)


def test_cli_zawieszenie_ustaw_kasowe_pokazuje_odpowiedz_na_liscie(tmp_path, capsys):
    _cfg, conn = _zasiej_podmiot(tmp_path, "miesieczna")
    oznacz_podmiot(conn)
    conn.close()
    konfiguracja = ["--config", str(tmp_path / "config.toml")]
    assert main([*konfiguracja, "podatki", "zawieszenie", "dodaj", "--od", "2027-02-01",
                 "--do", "2027-03-31", "--podstawa", "wniosek testowy"]) == 0
    capsys.readouterr()

    assert main([*konfiguracja, "podatki", "zawieszenie", "ustaw-kasowe", "--id", "1",
                 "--przychody-kasowe", "tak"]) == 0
    assert "Zapisano odpowiedź dla zawieszenia nr 1: przychody kasowe tak." in capsys.readouterr().out

    assert main([*konfiguracja, "podatki", "zawieszenie", "lista"]) == 0
    assert "metoda kasowa (art. 14c): tak" in capsys.readouterr().out


def test_ustaw_podmiot_powiazany_zapisuje_klucz_jak_w_kpir_i_dziennik(miesieczny):
    """Odpowiedź o powiązaniu trafia do tabeli pod kodem kraju i NIP tak jak w KPiR (spacje
    i wielkość liter nie tworzą drugiego kontrahenta). Zmiana zostaje w dzienniku z wartością
    poprzednią, tak jak metoda kasowa okresu."""
    cfg, conn = miesieczny
    uslugi_zawieszenie.ustaw_podmiot_powiazany(
        cfg, conn, kontekst_testowy(), identyfikator=" pl1234567890 ", podmiot_powiazany=True
    )
    uslugi_zawieszenie.ustaw_podmiot_powiazany(
        cfg, conn, kontekst_testowy(), identyfikator="PL1234567890", podmiot_powiazany=False
    )

    assert conn.execute("SELECT identyfikator, podmiot_powiazany FROM kontrahent_powiazany").fetchall() == [
        ("PL1234567890", 0)
    ]
    wpisy = conn.execute(
        "SELECT dane_przed, dane_po FROM dziennik_zdarzen WHERE operacja = 'kontrahent_podmiot_powiazany' ORDER BY id"
    ).fetchall()
    assert [(json.loads(przed), json.loads(po)) for przed, po in wpisy] == [
        ({"podmiot_powiazany": None}, {"podmiot_powiazany": 1, "identyfikator": "PL1234567890"}),
        ({"podmiot_powiazany": 1}, {"podmiot_powiazany": 0, "identyfikator": "PL1234567890"}),
    ]


def test_ustaw_podmiot_powiazany_odrzuca_identyfikator_bez_kraju_i_numeru(miesieczny):
    cfg, conn = miesieczny
    for zly in ("1234567890", "PL", "PL 123", "PL12-34"):
        with pytest.raises(NieprawidloweDaneError, match="nie jest identyfikatorem kontrahenta"):
            uslugi_zawieszenie.ustaw_podmiot_powiazany(
                cfg, conn, kontekst_testowy(), identyfikator=zly, podmiot_powiazany=True
            )
    assert conn.execute("SELECT COUNT(*) FROM kontrahent_powiazany").fetchone()[0] == 0


def test_cli_kontrahent_powiazany_potwierdza_zapis_i_odrzuca_zly_identyfikator(tmp_path, capsys):
    _cfg, conn = _zasiej_podmiot(tmp_path, "miesieczna")
    oznacz_podmiot(conn)
    conn.close()
    konfiguracja = ["--config", str(tmp_path / "config.toml")]

    assert main([*konfiguracja, "podatki", "zawieszenie", "kontrahent-powiazany",
                 "--identyfikator", "PL1234567890", "--podmiot-powiazany", "tak"]) == 0
    assert (
        "Zapisano odpowiedź o powiązaniu kontrahenta PL1234567890: tak."
        in capsys.readouterr().out
    )

    assert main([*konfiguracja, "podatki", "zawieszenie", "kontrahent-powiazany",
                 "--identyfikator", "1234567890", "--podmiot-powiazany", "nie"]) == 1
    assert "BŁĄD: „1234567890” nie jest identyfikatorem kontrahenta" in capsys.readouterr().out


def test_import_towarow_w_zawieszonym_miesiacu_jest_art_99_ust_7b_pkt_5(miesieczny):
    """Import towarów w zawieszonym miesiącu (art. 33a, czynność z art. 5 ust. 1 pkt 3) to obowiązek
    rozliczenia czynności opodatkowanej, więc JPK_V7M za ten miesiąc się składa (art. 99 ust. 7b pkt 5).
    Podatek z importu liczony ręcznie: 1000 zł x 23% = 230,00 zł (kwota z dokumentu celnego, bez kursu).
    Wrzesień bez importu zostaje bez JPK. Przed poprawką rejestr importu towarów nie był brany pod uwagę,
    więc sierpień dawał False."""
    cfg, conn = miesieczny
    _wpisz(conn, "2026-08-01", "2026-09-30")
    dotyczy = lambda okres: podatki_profil.jpk_dotyczy_okresu(cfg, conn, okres, OD_DZIALALNOSCI)
    assert dotyczy("2026-08") is False

    nabycie.zapisz_import(
        conn,
        dowod="IMP-ZAW-1",
        nazwa_dostawcy="Port Gdynia, zgłaszający testowy",
        data_dopuszczenia=date(2026, 8, 10),
        kwota=Decimal("1000"),
        stawka_vat="23",
        prawo_do_odliczenia="pelne",
        srodek_trwaly=False,
    )

    wiersze = conn.execute("SELECT rodzaj, okres, podatek_pln FROM rejestr_vat_nabycie_towarow").fetchall()
    assert [(w[0], w[1], Decimal(w[2])) for w in wiersze] == [("IMP", "2026-08", Decimal("230.00"))]
    assert dotyczy("2026-08") is True
    assert dotyczy("2026-09") is False


def _termin_zakupu_stub(monkeypatch):
    monkeypatch.setattr(
        faktury_odtworz, "termin_platnosci_zakupu_z_xml", lambda _conn, _id: date(2026, 9, 10)
    )


def test_korekta_zakupu_w_zawieszonym_miesiacu_zdejmuje_zwolnienie_jpk(miesieczny, monkeypatch):
    """Zawieszenie od 1.08 do 30.09.2026 obejmuje cały sierpień. Korekta zakupu -1000,00 zł netto i -230,00 zł VAT
    zmniejsza podatek naliczony, więc JPK za sierpień się składa (art. 99 ust. 7b pkt 5). Przed poprawką korekta
    zakupu nie była zdarzeniem i sierpień dawał False."""
    cfg, conn = miesieczny
    _wpisz(conn, "2026-08-01", "2026-09-30")
    _termin_zakupu_stub(monkeypatch)
    korekta = _dodaj_fakture_zakupu(conn, nr_ksef="KOR-ZAW-1", netto="-1000.00", vat="-230.00", data="2026-08-12")
    rv_model.zasilanie_zakup(conn, korekta, prawo_do_odliczenia="pelne")

    assert podatki_profil.jpk_dotyczy_okresu(cfg, conn, "2026-08", OD_DZIALALNOSCI) is True


def test_zwykly_zakup_w_zawieszonym_miesiacu_nie_zdejmuje_zwolnienia_jpk(miesieczny, monkeypatch):
    """Ten sam sierpień zawieszenia. Zwykły zakup 1000,00 zł netto i 230,00 zł VAT nie znosi zwolnienia: odliczenie
    naliczonego nie jest wymienione w art. 99 ust. 7b, więc JPK za sierpień nie powstaje."""
    cfg, conn = miesieczny
    _wpisz(conn, "2026-08-01", "2026-09-30")
    _termin_zakupu_stub(monkeypatch)
    zakup = _dodaj_fakture_zakupu(conn, nr_ksef="ZWYKLY-ZAW-1", netto="1000.00", vat="230.00", data="2026-08-12")
    rv_model.zasilanie_zakup(conn, zakup, prawo_do_odliczenia="pelne")

    assert podatki_profil.jpk_dotyczy_okresu(cfg, conn, "2026-08", OD_DZIALALNOSCI) is False


def test_niezaplacona_korekta_kasowa_w_zawieszonym_miesiacu_nie_zdejmuje_zwolnienia_jpk(miesieczny, monkeypatch, tmp_path):
    """Zakup kasowy 1000,00 zł netto i 230,00 zł VAT z 12.08.2026 bez zapłaty oraz jego korekta -100,00 zł netto
    i -23,00 zł VAT z 20.08.2026, też bez zapłaty. Na metodzie kasowej korekta zmniejsza odliczenie tylko o zapłacone
    kwoty, więc za sierpień wychodzi 0,00 zł: nic nie wchodzi do JPK i zawieszenie zostaje."""
    cfg, conn = miesieczny
    _wpisz(conn, "2026-08-01", "2026-09-30")
    _termin_zakupu_stub(monkeypatch)
    pierwotna = _faktura_kasowa(
        conn, nr="ZAW-KAS-1-FV", data="2026-08-12", netto="1000.00", vat="230.00",
        data_nadania="2026-08-12T10:00:05+00:00",
    )
    _zakup_kasowy(conn, pierwotna)
    korekta = _faktura_kasowa(
        conn, nr="ZAW-KAS-1", data="2026-08-20", netto="-100.00", vat="-23.00",
        data_nadania="2026-08-20T10:00:05+00:00",
        sciezka_xml=_xml_korekty(tmp_path, "ZAW-KAS-1.xml", "KSEF-ZAW-KAS-1-FV"),
    )
    _zakup_kasowy(conn, korekta)

    assert podatki_profil.jpk_dotyczy_okresu(cfg, conn, "2026-08", OD_DZIALALNOSCI) is False


def test_pracownica_na_urlopie_wychowawczym_nie_blokuje_zawieszenia(miesieczny, monkeypatch):
    """Art. 22 ust. 2: przedsiębiorca zatrudniający wyłącznie pracowników na urlopie może zawiesić.
    Okres od 1.02.2027 do 31.03.2027 to 28 + 31 = 59 dni, ponad minimum 30. Potwierdzenie trafia
    do dziennika z numerem umowy i rodzajem urlopu."""
    cfg, conn = miesieczny
    from eliczydlo.place import kartoteka as place_kartoteka

    monkeypatch.setattr(
        place_kartoteka,
        "lista_umow",
        lambda _conn: [_umowa_placowa("umowa_o_prace", date(2026, 1, 1), None)],
    )
    id_nowy = uslugi_zawieszenie.dodaj(
        cfg,
        conn,
        kontekst_testowy(),
        od_tekst="2027-02-01",
        do_tekst="2027-03-31",
        podstawa="wniosek testowy",
        urlopy_tekst="1=wychowawczy",
    )
    assert id_nowy == 1
    wpisy = conn.execute(
        "SELECT dane_po FROM dziennik_zdarzen WHERE operacja = 'zawieszenie_zapisane'"
    ).fetchall()
    assert [json.loads(w[0])["urlopy"] for w in wpisy] == [{"1": "wychowawczy"}]


def test_pracownik_bez_urlopu_blokuje_mimo_potwierdzenia_innego(miesieczny, monkeypatch):
    """Wyłącznie na urlopie: jedna potwierdzona pracownica nie wystarcza, gdy druga umowa o pracę
    bez potwierdzenia nachodzi na okres. Odmowa podaje numer tej umowy i nie zostawia wiersza."""
    cfg, conn = miesieczny
    from eliczydlo.place import kartoteka as place_kartoteka

    druga = dataclasses.replace(
        _umowa_placowa("umowa_o_prace", date(2026, 1, 1), None), id=2, imie="Beata"
    )
    monkeypatch.setattr(
        place_kartoteka,
        "lista_umow",
        lambda _conn: [_umowa_placowa("umowa_o_prace", date(2026, 1, 1), None), druga],
    )
    with pytest.raises(NieprawidloweDaneError, match="nr 2 Beata Testowa"):
        uslugi_zawieszenie.dodaj(
            cfg,
            conn,
            kontekst_testowy(),
            od_tekst="2027-02-01",
            do_tekst="2027-03-31",
            podstawa="wniosek testowy",
            urlopy_tekst="1=wychowawczy",
        )
    assert uslugi_zawieszenie.lista(conn) == []


def test_potwierdzenie_umowy_spoza_okresu_odmawia(miesieczny, monkeypatch):
    cfg, conn = miesieczny
    from eliczydlo.place import kartoteka as place_kartoteka

    monkeypatch.setattr(
        place_kartoteka,
        "lista_umow",
        lambda _conn: [_umowa_placowa("umowa_o_prace", date(2026, 1, 1), None)],
    )
    with pytest.raises(NieprawidloweDaneError, match="umowy nr 5"):
        uslugi_zawieszenie.dodaj(
            cfg,
            conn,
            kontekst_testowy(),
            od_tekst="2027-02-01",
            do_tekst="2027-03-31",
            podstawa="wniosek testowy",
            urlopy_tekst="5=macierzynski",
        )
    assert uslugi_zawieszenie.lista(conn) == []


def test_parsuj_urlopy_czyta_pary_i_odrzuca_zle_wpisy():
    assert uslugi_zawieszenie.parsuj_urlopy(" 3=wychowawczy, 4=rodzicielski ") == {
        3: "wychowawczy",
        4: "rodzicielski",
    }
    assert uslugi_zawieszenie.parsuj_urlopy("") == {}
    with pytest.raises(NieprawidloweDaneError, match="urlop_bezplatny"):
        uslugi_zawieszenie.parsuj_urlopy("3=urlop_bezplatny")
    with pytest.raises(NieprawidloweDaneError, match="dwa razy"):
        uslugi_zawieszenie.parsuj_urlopy("3=wychowawczy,3=rodzicielski")
    with pytest.raises(NieprawidloweDaneError, match="nie jest potwierdzeniem"):
        uslugi_zawieszenie.parsuj_urlopy("wychowawczy")


def test_cli_zawieszenie_dodaj_przyjmuje_potwierdzenie_urlopu(tmp_path, capsys, monkeypatch):
    _cfg, conn = _zasiej_podmiot(tmp_path, "miesieczna")
    oznacz_podmiot(conn)
    conn.close()
    from eliczydlo.place import kartoteka as place_kartoteka

    monkeypatch.setattr(
        place_kartoteka,
        "lista_umow",
        lambda _conn: [_umowa_placowa("umowa_o_prace", date(2026, 1, 1), None)],
    )
    assert (
        main(
            [
                "--config", str(tmp_path / "config.toml"), "podatki", "zawieszenie", "dodaj",
                "--od", "2027-02-01", "--do", "2027-03-31", "--podstawa", "wniosek testowy",
                "--urlopy", "1=wychowawczy",
            ]
        )
        == 0
    )
    assert "Zapisano zawieszenie nr 1 od 2027-02-01 do 2027-03-31." in capsys.readouterr().out


@pytest.mark.parametrize(
    "rodzaj",
    [
        "macierzynski",
        "na_warunkach_macierzynskiego",
        "uzupelniajacy_macierzynski",
        "wychowawczy",
        "opiekunczy",
        "rodzicielski",
    ],
)
def test_kazdy_urlop_z_art_22_ust_2_jest_przyjmowany(rodzaj):
    """Art. 22 ust. 2 Prawa przedsiębiorców wymienia sześć rodzajów urlopu. Każdy ma własny klucz, żaden nie wypada."""
    assert uslugi_zawieszenie.parsuj_urlopy(f"7={rodzaj}") == {7: rodzaj}


@pytest.mark.parametrize("rodzaj", ["ojcowski", "bezplatny"])
def test_urlop_spoza_art_22_ust_2_jest_odrzucany(rodzaj):
    with pytest.raises(NieprawidloweDaneError, match="nie jest potwierdzeniem urlopu"):
        uslugi_zawieszenie.parsuj_urlopy(f"7={rodzaj}")


def _zasilek_319_w_kartotece(conn, *, okres_od: str, okres_do: str, wymiar: str) -> None:
    """Zasiłek 319 (urlop rodzicielski) pracownicy nr 1 w tabeli RSA. Umowa nr 1 żyje tylko w monkeypatchowanej
    kartotece, więc klucz obcy do `umowa_placowa` nie ma wiersza; w tym teście wyłączamy go, a resztę zostawiamy."""
    conn.execute("PRAGMA foreign_keys = OFF")
    conn.execute(
        "INSERT INTO nieobecnosc_zus_rsa (umowa_placowa_id, miesiac_naleznosci, kod_swiadczenia, okres_od, okres_do, "
        "wymiar_pracy) VALUES (1, '2027-01', '319', ?, ?, ?)",
        (okres_od, okres_do, wymiar),
    )


def test_urlop_rodzicielski_z_zasilkiem_319_z_praca_odmawia_zawieszenia(miesieczny, monkeypatch):
    """Art. 22 ust. 2: pracownik, który łączy urlop rodzicielski z pracą u tego pracodawcy, nie daje podstawy.
    Zasiłek 319 z wymiarem 0,5 obejmuje 15.01-30.04.2027, a zawieszenie 1.02-31.03.2027 leży w jego środku.
    Odmowa nazywa pracownika i okres zasiłku, a wiersz zawieszenia nie powstaje."""
    cfg, conn = miesieczny
    from eliczydlo.place import kartoteka as place_kartoteka

    monkeypatch.setattr(
        place_kartoteka, "lista_umow", lambda _conn: [_umowa_placowa("umowa_o_prace", date(2026, 1, 1), None)]
    )
    _zasilek_319_w_kartotece(conn, okres_od="2027-01-15", okres_do="2027-04-30", wymiar="0.5")
    with pytest.raises(NieprawidloweDaneError, match="zasiłek 319.*0.5.*2027-01-15.*obejmuje początek") as blad:
        uslugi_zawieszenie.dodaj(
            cfg,
            conn,
            kontekst_testowy(),
            od_tekst="2027-02-01",
            do_tekst="2027-03-31",
            podstawa="wniosek testowy",
            urlopy_tekst="1=rodzicielski",
        )
    assert "nr 1" in str(blad.value)
    assert uslugi_zawieszenie.lista(conn) == []


def test_urlop_rodzicielski_bez_pracy_przechodzi_i_oswiadczenie_trafia_do_dziennika(miesieczny, monkeypatch):
    """Zasiłek 319 z wymiarem 0 nie jest pracą, więc zawieszenie przechodzi. Rodzaj `rodzicielski` to oświadczenie,
    że pracownik nie łączy urlopu z pracą; dziennik ma je jako osobną listę numerów umów."""
    cfg, conn = miesieczny
    from eliczydlo.place import kartoteka as place_kartoteka

    monkeypatch.setattr(
        place_kartoteka, "lista_umow", lambda _conn: [_umowa_placowa("umowa_o_prace", date(2026, 1, 1), None)]
    )
    _zasilek_319_w_kartotece(conn, okres_od="2027-01-15", okres_do="2027-04-30", wymiar="0")
    id_nowy = uslugi_zawieszenie.dodaj(
        cfg,
        conn,
        kontekst_testowy(),
        od_tekst="2027-02-01",
        do_tekst="2027-03-31",
        podstawa="wniosek testowy",
        urlopy_tekst="1=rodzicielski",
    )
    assert id_nowy == 1
    wpisy = conn.execute(
        "SELECT dane_po FROM dziennik_zdarzen WHERE operacja = 'zawieszenie_zapisane'"
    ).fetchall()
    (dane,) = [json.loads(w[0]) for w in wpisy]
    assert dane["oswiadczenie_nie_laczy_z_praca"] == [1]
    assert dane["urlopy"] == {"1": "rodzicielski"}


def test_zasilek_319_poza_okresem_zawieszenia_nie_odmawia(miesieczny, monkeypatch):
    """Zasiłek 319 z wymiarem 0,5 w maju i czerwcu 2027 nie nachodzi na zawieszenie 1.02-31.03.2027."""
    cfg, conn = miesieczny
    from eliczydlo.place import kartoteka as place_kartoteka

    monkeypatch.setattr(
        place_kartoteka, "lista_umow", lambda _conn: [_umowa_placowa("umowa_o_prace", date(2026, 1, 1), None)]
    )
    _zasilek_319_w_kartotece(conn, okres_od="2027-05-01", okres_do="2027-06-30", wymiar="0.5")
    id_nowy = uslugi_zawieszenie.dodaj(
        cfg,
        conn,
        kontekst_testowy(),
        od_tekst="2027-02-01",
        do_tekst="2027-03-31",
        podstawa="wniosek testowy",
        urlopy_tekst="1=rodzicielski",
    )
    assert id_nowy == 1


def _wpis_kpir(conn: sqlite3.Connection, data: str, kwota: str) -> int:
    """Wpis KPiR z datą `data` (RRRR-MM-DD) i kwotą ze znakiem, wpisany wprost jak w testach wyżej."""
    kursor = conn.execute(
        "INSERT INTO kpir_wpis (rok, lp, miesiac, data_zdarzenia, kol5_id_podatkowy_kraj, kol8_opis, zrodlo_typ,"
        " kol11_razem_przychod, kol16_razem_wydatki)"
        " VALUES (?, 1, ?, ?, 'PL1234567890', 'Wpis testowy', 'faktura_zakupu', ?, '0')",
        (int(data[:4]), data[:7], data, kwota),
    )
    return kursor.lastrowid


def test_ustaw_wpis_kasowy_zapisuje_odpowiedz_i_dziennik(miesieczny):
    """Odpowiedź o metodzie kasowej dla jednego wpisu KPiR w zawieszeniu (korekta albo faktura zaliczkowa,
    której seria nie mówi o metodzie). Usługa zwraca zdanie, które widzi CLI, okno i strona. Zmiana trafia do
    dziennika z wartością poprzednią: brak odpowiedzi, potem tak, potem nie."""
    cfg, conn = miesieczny
    _wpisz(conn, "2027-02-01", "2027-03-31")
    wpis = wpis_korekty_sprzedazy(conn, "2027-02-10", "-500")

    zdanie = uslugi_zawieszenie.ustaw_wpis_kasowy(cfg, conn, kontekst_testowy(), kpir_wpis_id=wpis, kasowy=True)
    assert zdanie == (
        f"Zapisano metodę kasową wpisu KPiR nr {wpis} (Lp. 1, 2027-02-10, kontrahent PL1234567890, "
        "przychód -500 zł): tak."
    )
    assert conn.execute("SELECT kpir_wpis_id, kasowy FROM zawieszenie_wpis_kasowy").fetchall() == [(wpis, 1)]

    uslugi_zawieszenie.ustaw_wpis_kasowy(cfg, conn, kontekst_testowy(), kpir_wpis_id=wpis, kasowy=False)
    assert conn.execute("SELECT kasowy FROM zawieszenie_wpis_kasowy").fetchall() == [(0,)]
    assert [
        (json.loads(przed), json.loads(po))
        for przed, po in conn.execute(
            "SELECT dane_przed, dane_po FROM dziennik_zdarzen WHERE operacja = 'zawieszenie_wpis_kasowy' ORDER BY id"
        ).fetchall()
    ] == [({"kasowy": None}, {"kasowy": 1}), ({"kasowy": 1}, {"kasowy": 0})]


def test_ustaw_wpis_kasowy_poza_zawieszeniem_to_odmowa(miesieczny):
    """Odpowiedź dotyczy tylko wpisu z datą w zawieszeniu. Ręcznie: 5.10.2027 jest poza zawieszeniem
    1.02–31.03.2027, więc wpis nie należy do żadnego okresu zawieszenia i odpowiedź o nim jest odmową bez zapisu."""
    cfg, conn = miesieczny
    _wpisz(conn, "2027-02-01", "2027-03-31")
    wpis = _wpis_kpir(conn, "2027-10-05", "100")

    with pytest.raises(NieprawidloweDaneError, match="nie jest w żadnym okresie zawieszenia"):
        uslugi_zawieszenie.ustaw_wpis_kasowy(cfg, conn, kontekst_testowy(), kpir_wpis_id=wpis, kasowy=True)
    assert conn.execute("SELECT COUNT(*) FROM zawieszenie_wpis_kasowy").fetchone()[0] == 0


def test_ustaw_wpis_kasowy_nieistniejacego_wpisu_to_odmowa(miesieczny):
    cfg, conn = miesieczny
    with pytest.raises(NieprawidloweDaneError, match="Nie ma wpisu KPiR nr 999"):
        uslugi_zawieszenie.ustaw_wpis_kasowy(cfg, conn, kontekst_testowy(), kpir_wpis_id=999, kasowy=True)


def test_cli_wpis_kasowy_pokazuje_zdanie_z_uslugi(tmp_path, capsys):
    _cfg, conn = _zasiej_podmiot(tmp_path, "miesieczna")
    oznacz_podmiot(conn)
    _wpisz(conn, "2027-02-01", "2027-03-31")
    wpis = wpis_korekty_sprzedazy(conn, "2027-02-10", "-500")
    conn.commit()
    conn.close()
    konfiguracja = ["--config", str(tmp_path / "config.toml")]

    assert main([*konfiguracja, "podatki", "zawieszenie", "wpis-kasowy", "--kpir", str(wpis), "--kasowy", "tak"]) == 0
    assert (
        f"Zapisano metodę kasową wpisu KPiR nr {wpis} (Lp. 1, 2027-02-10, kontrahent PL1234567890, "
        "przychód -500 zł): tak."
    ) in capsys.readouterr().out


def test_ustaw_wpis_kasowy_dla_kosztu_w_zawieszeniu_to_odmowa(miesieczny):
    """Odpowiedź o metodzie kasowej dotyczy tylko sprzedaży (korekta albo faktura zaliczkowa). Wpis kosztowy
    z datą w zawieszeniu nie ma czego rozstrzygać: odmowa bez zapisu, zanim „tak” z pomyłki wyda się potwierdzeniem.
    Przed poprawką usługa potwierdzała zapis, a roczne rozliczenie dalej odmawiało o właściwy wpis."""
    cfg, conn = miesieczny
    _wpisz(conn, "2027-02-01", "2027-03-31")
    wpis = _wpis_kpir(conn, "2027-02-10", "-500")
    conn.execute("UPDATE kpir_wpis SET zrodlo_typ = 'faktura_zakupu' WHERE id = ?", (wpis,))

    with pytest.raises(NieprawidloweDaneError, match="nie jest sprzedażą"):
        uslugi_zawieszenie.ustaw_wpis_kasowy(cfg, conn, kontekst_testowy(), kpir_wpis_id=wpis, kasowy=True)
    assert conn.execute("SELECT COUNT(*) FROM zawieszenie_wpis_kasowy").fetchone()[0] == 0


def test_ustaw_wpis_kasowy_dla_zwyklej_faktury_fv_to_odmowa(miesieczny):
    """Zwykła faktura FV nie wymaga odpowiedzi o metodzie: seria FV ma własną regułę terminu i metody. Wpis
    sprzedaży z tą serią też dostaje odmowę, bo odpowiedź dotyczy tylko korekty albo faktury zaliczkowej."""
    cfg, conn = miesieczny
    _wpisz(conn, "2027-02-01", "2027-03-31")
    wpis = _wpis_kpir(conn, "2027-02-10", "1000")
    conn.execute("UPDATE kpir_wpis SET zrodlo_typ = 'faktura_sprzedazy' WHERE id = ?", (wpis,))
    conn.execute(
        "INSERT INTO faktura_sprzedazy (id, numer, rok, nr_w_roku, seria, data_wystawienia, data_sprzedazy, "
        "usluga_budowlana) VALUES (1, 'FV/2027/1', 2027, 1, 'FV', '2027-02-10', '2027-02-10', 0)"
    )
    conn.execute("UPDATE kpir_wpis SET zrodlo_id = 1 WHERE id = ?", (wpis,))

    with pytest.raises(NieprawidloweDaneError, match="nie jest sprzedażą"):
        uslugi_zawieszenie.ustaw_wpis_kasowy(cfg, conn, kontekst_testowy(), kpir_wpis_id=wpis, kasowy=False)
    assert conn.execute("SELECT COUNT(*) FROM zawieszenie_wpis_kasowy").fetchone()[0] == 0


def test_zaplacona_korekta_kasowa_w_zawieszonym_miesiacu_zdejmuje_zwolnienie_jpk(miesieczny, monkeypatch, tmp_path):
    """Zakup kasowy 1230,00 zł brutto (1000,00 netto + 230,00 VAT) zapłacony w całości 25.08.2026, a w zawieszonym
    sierpniu jego korekta -100,00 zł netto i -23,00 zł VAT z 20.08.2026. Ręcznie: zapłata pokrywa cały zakup, więc
    korekta wchodzi w sierpniu ze zmniejszeniem VAT -23,00 zł. Ujemna kwota w `zakupy_okresu` rozstrzyga JPK na
    „dotyczy” (art. 99 ust. 7b pkt 5), więc za sierpień zwolnienie zostaje zdjęte. Test pilnuje tej gałęzi, którą
    zależy od reguły zakupu kasowego, nie od odmowy wpisu."""
    cfg, conn = miesieczny
    _wpisz(conn, "2026-08-01", "2026-09-30")
    _termin_zakupu_stub(monkeypatch)
    pierwotna = _faktura_kasowa(
        conn, nr="ZAW-KAS-2-FV", data="2026-08-12", netto="1000.00", vat="230.00",
        data_nadania="2026-08-12T10:00:05+00:00",
    )
    conn.execute(
        "INSERT INTO vat_kasowy_zaplata_zakup (faktura_zakupu_id, data_zaplaty, kwota_brutto) "
        "VALUES (?, '2026-08-25', '1230.00')",
        (pierwotna,),
    )
    conn.commit()
    _zakup_kasowy(conn, pierwotna)
    korekta = _faktura_kasowa(
        conn, nr="ZAW-KAS-2", data="2026-08-20", netto="-100.00", vat="-23.00",
        data_nadania="2026-08-20T10:00:05+00:00",
        sciezka_xml=_xml_korekty(tmp_path, "ZAW-KAS-2.xml", "KSEF-ZAW-KAS-2-FV"),
    )
    _zakup_kasowy(conn, korekta)

    assert podatki_profil.jpk_dotyczy_okresu(cfg, conn, "2026-08", OD_DZIALALNOSCI) is True


def test_ustaw_wpis_kasowy_dla_korekty_bez_identyfikatora_kontrahenta_to_odmowa(miesieczny):
    """Korekta FK dla osoby bez identyfikatora podatkowego (kol. 5 to sam kod kraju) wychodzi z art. 14c: roczne
    rozliczenie jej nie pyta, więc odpowiedź o metodzie nie miałaby skutku. Ręcznie: korekta −500,00 zł z 10.02.2027
    w zawieszeniu 1.02–31.03.2027. Odmowa przed zapisem, bez wiersza w `zawieszenie_wpis_kasowy`."""
    cfg, conn = miesieczny
    _wpisz(conn, "2027-02-01", "2027-03-31")
    wpis = wpis_korekty_sprzedazy(conn, "2027-02-10", "-500", kol5="PL")

    with pytest.raises(NieprawidloweDaneError, match="nie jest sprzedażą"):
        uslugi_zawieszenie.ustaw_wpis_kasowy(cfg, conn, kontekst_testowy(), kpir_wpis_id=wpis, kasowy=True)
    assert conn.execute("SELECT COUNT(*) FROM zawieszenie_wpis_kasowy").fetchone()[0] == 0
