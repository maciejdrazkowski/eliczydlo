"""Sposób wpłacania zaliczek PIT (art. 44 ustawy o PIT), podstawa uproszczona i progi VAT (krok 1, 3, 4).

Brak `zaliczki_sposob` w profilu to zaliczki miesięczne, jak przed zmianą. Kwartalne wymagają
małego podatnika albo nowego przedsiębiorcy. Uproszczone liczą się z dochodu z zeznania, który
wpisuje człowiek, i nie zgadują go.
"""

from __future__ import annotations

import shutil
from datetime import date
from decimal import Decimal
from types import SimpleNamespace

import pytest

from eliczydlo.bledy import NieprawidloweDaneError, PodatkiError
from eliczydlo.core import db
from eliczydlo.kpir import model as kpir_model
from eliczydlo.kpir import zamkniecie_roku as kpir_zamkniecie_roku
from eliczydlo.podatki import deklaracja
from eliczydlo.podatki import maly_podatnik as podatki_maly
from eliczydlo.podatki import pit36l_xml
from eliczydlo.podatki import profil as podatki_profil
from eliczydlo.podatki import rejestr_regul
from eliczydlo.podatki import zaliczki_sposob as podatki_zaliczki
from eliczydlo.uslugi import skrzynka as uslugi_skrzynka
from eliczydlo.uslugi import zaliczki_sposob as uslugi_zaliczki
from tests.conftest import kontekst_testowy, oznacz_podmiot


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    yield polaczenie
    polaczenie.close()


def _remanenty_roku_2026(conn) -> None:
    """Remanent początkowy i końcowy 2026. Sposób zaliczek roku to dane zeznania, a zeznanie liczy miesiące do końca
    działalności, czyli do remanentu końcowego (`kpir.zamkniecie_roku.ostatni_dzien_jdg`). Zeznanie roku bez tego
    remanentu nie istnieje, więc bez niego test nie opisuje żadnej ścieżki programu."""
    kpir_model.zapisz_remanent_poczatkowy(conn, rok=2026, data_spisu=date(2025, 12, 31), wartosc=Decimal("0"))
    kpir_zamkniecie_roku.zapisz_remanent_koncowy(conn, rok=2026, data_spisu=date(2026, 12, 31), wartosc=Decimal("0"))


def _profil(conn, *, od: date = date(2026, 1, 1), **nadpisz) -> int:
    pola = dict(
        obowiazuje_od=od,
        obowiazuje_do=None,
        forma_opodatkowania="liniowy",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="1435",
        nazwa_urzedu="Urząd Skarbowy Warszawa-Śródmieście",
        adres_urzedu="ul. Marszałkowska 100/102",
    )
    pola.update(nadpisz)
    return podatki_profil.zapisz(conn, **pola)


# --- sposób zaliczek z profilu -----------------------------------------------------------


def test_bez_wyboru_sposobu_sa_zaliczki_miesieczne(conn):
    _profil(conn)
    assert podatki_zaliczki.sposob_na_dzien(conn, date(2026, 6, 1)) == "miesieczne"


def test_bez_zadnego_profilu_sa_zaliczki_miesieczne(conn):
    assert podatki_zaliczki.sposob_na_dzien(conn, date(2026, 6, 1)) == "miesieczne"


def test_zapis_profilu_przechowuje_sposob_zaliczek(conn):
    _profil(conn, zaliczki_sposob="uproszczone")
    assert podatki_zaliczki.sposob_na_dzien(conn, date(2026, 6, 1)) == "uproszczone"


def test_nieznany_sposob_zaliczek_jest_odrzucany_przed_zapisem(conn):
    with pytest.raises(NieprawidloweDaneError):
        _profil(conn, zaliczki_sposob="rocznie")
    assert podatki_profil.lista(conn) == ()


# --- kwartalne: przysługują małemu podatnikowi albo nowemu przedsiębiorcy --------------------


def test_kwartalne_odmawia_podatnikowi_ponad_limit_malego(conn):
    # Zaliczki kwartalne wymagają kursu euro, a przychód 2025 jest powyżej limitu.
    podatki_maly.zapisz_kurs(
        conn,
        rok=2026,
        kurs=Decimal("4.2500"),
        tabela="193/A/NBP/2025",
        data_publikacji=date(2025, 10, 1),
    )
    with pytest.raises(PodatkiError) as blad:
        podatki_zaliczki.kwartalne_dopuszczone(
            conn,
            rok=2026,
            rok_startu=2020,
            przychod_roku_poprzedniego=Decimal("10000000"),
        )
    assert blad.value.kod == "podatki.zaliczki_kwartalne_niedozwolone"


def test_kwartalne_przysluguje_w_pierwszym_roku_dzialalnosci(conn):
    # Nowy przedsiębiorca: zaliczki kwartalne bez badania limitu (art. 44 ust. 3h).
    podatki_zaliczki.kwartalne_dopuszczone(
        conn,
        rok=2026,
        rok_startu=2026,
        przychod_roku_poprzedniego=Decimal("10000000"),
    )


# --- uproszczone: podstawa z dochodu wpisanego przez człowieka ---------------------------------


def test_podstawa_uproszczona_bez_wpisu_odmawia(conn):
    with pytest.raises(PodatkiError) as blad:
        podatki_zaliczki.dochod_podstawy_uproszczonej(conn, 2026)
    assert blad.value.kod == "podatki.zaliczka_uproszczona_brak_podstawy"


def test_podstawa_uproszczona_bierze_dochod_r1_gdy_przekracza_prog(conn):
    # Próg art. 44 ust. 6b pkt 2 z rejestru: 3600 zł / 12 % = 30 000 zł.
    podstawa = podatki_zaliczki.zapisz_podstawe(
        conn, rok=2026, dochod_r1=Decimal("120000"), dochod_r2=None
    )
    assert podatki_zaliczki.dochod_podstawy_uproszczonej(conn, 2026) == Decimal("120000")
    assert podstawa.dochod_r1 == Decimal("120000")


def test_podstawa_uproszczona_gdy_r1_ponizej_progu_bierze_r2(conn):
    podatki_zaliczki.zapisz_podstawe(
        conn, rok=2026, dochod_r1=Decimal("10000"), dochod_r2=Decimal("80000")
    )
    assert podatki_zaliczki.dochod_podstawy_uproszczonej(conn, 2026) == Decimal("80000")


def test_podstawa_uproszczona_ponizej_progu_w_obu_latach_odmawia(conn):
    podatki_zaliczki.zapisz_podstawe(
        conn, rok=2026, dochod_r1=Decimal("10000"), dochod_r2=Decimal("20000")
    )
    with pytest.raises(PodatkiError) as blad:
        podatki_zaliczki.dochod_podstawy_uproszczonej(conn, 2026)
    assert blad.value.kod == "podatki.zaliczka_uproszczona_niemozliwa"


def test_podstawa_bez_zadnej_kwoty_nie_zostaje_zapisana(conn):
    with pytest.raises(NieprawidloweDaneError):
        podatki_zaliczki.zapisz_podstawe(conn, rok=2026, dochod_r1=None, dochod_r2=None)
    assert podatki_zaliczki.podstawa(conn, 2026) is None


def test_zaliczki_2027_pytaja_o_zeznanie_zlozone_w_2026_czyli_za_2025(conn):
    # Art. 44 ust. 6b pkt 1: zeznanie złożone w roku 2026 to dowód za 2025. Komunikat nie może
    # nazywać go zeznaniem za 2026.
    with pytest.raises(PodatkiError) as blad:
        podatki_zaliczki.dochod_podstawy_uproszczonej(conn, 2027)
    assert blad.value.kod == "podatki.zaliczka_uproszczona_brak_podstawy"
    assert "złożonego w 2026 (za 2025)" in str(blad.value)


def test_r1_ponizej_progu_pyta_o_zeznanie_za_2024_nie_za_2025(conn):
    # Zeznanie złożone w 2026 (za 2025) z dochodem 20 000 zł nie przekracza progu 30 000 zł, więc
    # podstawą jest zeznanie złożone w 2025 (za 2024), a program pyta o nie właśnie o 2025.
    podatki_zaliczki.zapisz_podstawe(conn, rok=2027, dochod_r1=Decimal("20000"), dochod_r2=None)
    with pytest.raises(PodatkiError) as blad:
        podatki_zaliczki.dochod_podstawy_uproszczonej(conn, 2027)
    assert blad.value.kod == "podatki.zaliczka_uproszczona_brak_podstawy"
    assert "złożonego w 2025 (za 2024)" in str(blad.value)


def test_migracja_0253_czysci_stare_podstawy_i_odmawia_zaliczek(tmp_path):
    # Wpis z kwotami sprzed 0253 liczył się z lat o rok za wczesnych. Migracja musi je wyczyścić: wtedy
    # program odmawia zamiast liczyć zaliczki za zły rok.
    katalog = tmp_path / "przed0253"
    katalog.mkdir()
    for plik in db.dostepne_migracje():
        if plik.stem < "0253":
            shutil.copy(plik, katalog / plik.name)
    conn = db.polacz(tmp_path / "przed0253.db")
    db.migruj(conn, katalog=katalog)
    conn.execute(
        "INSERT INTO zaliczka_uproszczona_podstawa (rok_podatkowy, dochod_r1, dochod_r2) VALUES (?, ?, ?)",
        (2027, "120000", "150000"),
    )
    conn.commit()

    db.migruj(conn)

    assert conn.execute(
        "SELECT dochod_r1, dochod_r2 FROM zaliczka_uproszczona_podstawa WHERE rok_podatkowy = 2027"
    ).fetchall() == [(None, None)]
    with pytest.raises(PodatkiError) as blad:
        podatki_zaliczki.dochod_podstawy_uproszczonej(conn, 2027)
    assert blad.value.kod == "podatki.zaliczka_uproszczona_brak_podstawy"
    conn.close()


def test_r1_ponizej_progu_bierze_zeznanie_za_2024_2027(conn):
    podatki_zaliczki.zapisz_podstawe(conn, rok=2027, dochod_r1=Decimal("20000"), dochod_r2=Decimal("120000"))
    assert podatki_zaliczki.dochod_podstawy_uproszczonej(conn, 2027) == Decimal("120000")


def test_podstawa_ujemna_jest_odrzucana(conn):
    with pytest.raises(NieprawidloweDaneError) as blad:
        podatki_zaliczki.zapisz_podstawe(
            conn, rok=2026, dochod_r1=Decimal("-100"), dochod_r2=None
        )
    assert blad.value.kod == "podatki.zaliczka_uproszczona_ujemna"


def test_usluga_odrzuca_nieczytelna_kwote_zamiast_zera(conn):
    with pytest.raises(NieprawidloweDaneError):
        uslugi_zaliczki.zapisz_podstawe_uproszczona(
            conn,
            kontekst=kontekst_testowy(),
            rok=2026,
            dochod_r1="sto tysięcy",
            dochod_r2=None,
        )
    assert podatki_zaliczki.podstawa(conn, 2026) is None


def test_usluga_zapisuje_podstawe_i_kwote_z_przecinkiem(conn):
    uslugi_zaliczki.zapisz_podstawe_uproszczona(
        conn,
        kontekst=kontekst_testowy(),
        rok=2026,
        dochod_r1="120 000,50",
        dochod_r2=None,
    )
    assert podatki_zaliczki.podstawa(conn, 2026).dochod_r1 == Decimal("120000.50")


# --- terminy kwartalnych zaliczek --------------------------------------------------------------


def test_zaliczka_kwartalna_platna_tylko_za_ostatni_miesiac_kwartalu(conn):
    _profil(conn, zaliczki_sposob="kwartalne")
    assert podatki_zaliczki.zaliczka_platna_za_okres(conn, "2026-03", date(2026, 1, 1))
    assert not podatki_zaliczki.zaliczka_platna_za_okres(conn, "2026-04", date(2026, 1, 1))
    assert podatki_zaliczki.zaliczka_platna_za_okres(conn, "2026-06", date(2026, 1, 1))


def test_skrzynka_zaliczka_kwartalna_od_polowy_miesiaca_startu(conn):
    # Ten sam błąd co w zaległościach: sposób z 1.05 (przed startem) dałby miesięczną wpłatę w maju.
    _profil(conn, od=date(2026, 5, 15), zaliczki_sposob="kwartalne")
    profil = podatki_profil.obowiazujacy(conn, date(2026, 5, 15))
    cfg = SimpleNamespace(data_rozpoczecia=date(2026, 5, 15))
    assert uslugi_skrzynka._wplata_za_okres(cfg, conn, "2026-05", profil) is None


def test_zaliczka_miesieczna_platna_za_kazdy_miesiac(conn):
    _profil(conn)
    assert podatki_zaliczki.zaliczka_platna_za_okres(conn, "2026-04", date(2026, 1, 1))


def test_zaliczka_kwartalna_od_polowy_miesiaca_startu_bierze_profil_z_dnia_startu(conn):
    # Start 15.05.2026 z zaliczkami kwartalnymi. Maj nie kończy kwartału, więc zaliczki za maj nie ma.
    # Gdyby sposób brano z 1.05 (przed profilem), wyszłoby miesięczne i płatne, czyli błąd.
    _profil(conn, od=date(2026, 5, 15), zaliczki_sposob="kwartalne")
    assert not podatki_zaliczki.zaliczka_platna_za_okres(conn, "2026-05", date(2026, 5, 15))
    assert podatki_zaliczki.zaliczka_platna_za_okres(conn, "2026-06", date(2026, 5, 15))


def test_sposob_roku_startu_w_polowie_miesiaca_nie_daje_mieszanki(conn, monkeypatch):
    # Start 15.03.2026 z zaliczkami kwartalnymi: marzec bierze profil z 15.03 (nie z 1.03, przed profilem),
    # więc cały rok ma jeden sposób i zeznanie nie odmawia.
    _profil(conn, od=date(2026, 3, 15), zaliczki_sposob="kwartalne")
    _remanenty_roku_2026(conn)
    monkeypatch.setattr(
        pit36l_xml.kpir_zamkniecie_roku,
        "miesiace_roku",
        lambda _conn, _rok: [f"2026-{m:02d}" for m in range(3, 13)],
    )
    assert pit36l_xml.sposob_zaliczek_roku(conn, 2026, date(2026, 3, 15)) == "kwartalne"


def test_zapis_samego_r2_nie_kasuje_r1(conn):
    # Odmowa każe wpisać r2 po r1 (i odwrotnie). Każdy zapis zostawia drugą kwotę, której nie podano.
    podatki_zaliczki.zapisz_podstawe(conn, rok=2026, dochod_r1=Decimal("10000"), dochod_r2=None)
    podatki_zaliczki.zapisz_podstawe(conn, rok=2026, dochod_r1=None, dochod_r2=Decimal("80000"))
    podstawa = podatki_zaliczki.podstawa(conn, 2026)
    assert (podstawa.dochod_r1, podstawa.dochod_r2) == (Decimal("10000"), Decimal("80000"))
    # 10 000 zł nie przekracza progu 30 000 zł, więc podstawą jest 80 000 zł.
    assert podatki_zaliczki.dochod_podstawy_uproszczonej(conn, 2026) == Decimal("80000")


def test_zaliczka_kwartalna_od_polowy_miesiaca_startu_czyta_profil_dnia_startu(conn):
    # Profil kwartalny od 15.01.2026: 1.01 profilu nie ma, więc styczniowy dzień dałby zaliczkę miesięczną.
    # Styczeń nie kończy kwartału, więc zaliczki za niego nie ma; marzec (koniec I kwartału) jest płatny.
    _profil(conn, od=date(2026, 1, 15), zaliczki_sposob="kwartalne")
    assert not podatki_zaliczki.zaliczka_platna_za_okres(conn, "2026-01", od_dzialalnosci=date(2026, 1, 15))
    assert podatki_zaliczki.zaliczka_platna_za_okres(conn, "2026-03", od_dzialalnosci=date(2026, 1, 15))


def test_wplata_zaliczki_od_polowy_miesiaca_startu_nie_jest_miesieczna(conn):
    # Ta sama zasada w terminarzu i skrzynce: sposob z profilu dnia startu, nie z 1. dnia miesiąca.
    _profil(conn, od=date(2026, 1, 15), zaliczki_sposob="kwartalne")
    cfg = SimpleNamespace(data_rozpoczecia=date(2026, 1, 15))
    profil = podatki_profil.na_dzien_albo_brak(conn, date(2026, 1, 15))
    assert uslugi_skrzynka._wplata_za_okres(cfg, conn, "2026-01", profil) is None


def test_sposob_zaliczek_roku_czyta_profil_dnia_startu(conn, monkeypatch):
    # Start 15.03.2026 z kwartalnymi zaliczkami: 1.03 profilu nie ma. Dawny odczyt z 1. dnia dawał marzec
    # miesięczny i kwiecień kwartalny, więc rok odmawiał. Od dnia startu rok ma jeden sposób: kwartalne.
    monkeypatch.setattr(
        kpir_zamkniecie_roku, "miesiace_roku", lambda _conn, _rok: ["2026-03", "2026-04"]
    )
    _profil(conn, od=date(2026, 3, 15), zaliczki_sposob="kwartalne")
    _remanenty_roku_2026(conn)
    assert pit36l_xml.sposob_zaliczek_roku(conn, 2026) == "kwartalne"


# --- próg VAT: klucz zależy od cechy podatnika, nie od kwoty ------------------------------------


def test_intermediary_bez_flagi_dostaje_standardowy_limit(conn):
    _profil(conn)
    assert podatki_maly.klucz_limitu_vat(conn, rok=2026) == rejestr_regul.MALY_PODATNIK_VAT_EURO


def test_intermediary_z_flaga_dostaje_limit_45_000(conn):
    _profil(conn, posrednik_art2pkt25b=True)
    assert (
        podatki_maly.klucz_limitu_vat(conn, rok=2026)
        == rejestr_regul.MALY_PODATNIK_VAT_POSREDNIK_EURO
    )


def test_brak_odpowiedzi_o_posrednika_to_standardowy_limit(conn):
    _profil(conn, posrednik_art2pkt25b=None)
    assert podatki_maly.klucz_limitu_vat(conn, rok=2026) == rejestr_regul.MALY_PODATNIK_VAT_EURO


def test_prog_czynnego_vat_liczy_sprzedaz_brutto(conn):
    """Czynny w VAT w 2025 r.: sprzedaż brutto z raportu kasy 8 610 000 zł (netto 7 000 000 zł × 1,23).
    Limit 2026 przy kursie 4,2500: 2 000 000 euro × 4,25 = 8 500 000 zł. Netto 7 000 000 zł mieściłoby się
    w limicie, brutto nie, więc kwartalne są odmowne. Przed poprawką program liczył netto z KPiR."""
    _profil(conn, od=date(2020, 1, 1))
    conn.execute(
        "INSERT INTO rejestr_vat_raport_kasy (okres, dowod_sprzedazy, data_raportu, stawka, brutto, netto, "
        "podatek, k_19, k_20) VALUES ('2025-06', 'RO/2025/0001', '2025-06-10', '23', '8610000.00', "
        "'7000000.00', '1610000.00', '7000000.00', '1610000.00')"
    )
    conn.commit()
    podatki_maly.zapisz_kurs(
        conn, rok=2026, kurs=Decimal("4.2500"), tabela="193/A/NBP/2025", data_publikacji=date(2025, 10, 1)
    )
    przychod = deklaracja._przychod_roku_do_progu(conn, 2025)
    assert przychod == Decimal("8610000.00")
    with pytest.raises(PodatkiError) as blad:
        podatki_zaliczki.kwartalne_dopuszczone(
            conn, rok=2026, rok_startu=2020, przychod_roku_poprzedniego=przychod
        )
    assert blad.value.kod == "podatki.zaliczki_kwartalne_niedozwolone"


def test_prog_zwolnionego_z_vat_liczy_przychod_kpir(conn):
    """Zwolniony z VAT w 2025 r.: w KPiR nie ma VAT, więc przychód 7 000 000 zł z KPiR to wartość progu."""
    _profil(conn, od=date(2020, 1, 1), status_vat="zwolniony")
    kpir_model.zapisz_remanent_poczatkowy(conn, rok=2025, data_spisu=date(2025, 1, 1), wartosc=Decimal("0"))
    kpir_model.zaksieguj_przychod(
        conn,
        rok=2025,
        miesiac="2025-06",
        data_zdarzenia=date(2025, 6, 10),
        kraj_kontrahenta="PL",
        nip_kontrahenta="9990001122",
        nazwa_kontrahenta="Kontrahent",
        opis="Faktura 1",
        kwota_netto=Decimal("7000000"),
        nip_pracodawcow=[],
    )
    assert deklaracja._przychod_roku_do_progu(conn, 2025) == Decimal("7000000")


def test_brak_danych_za_rok_poprzedni_odmawia_zamiast_zerowego_przychodu(conn):
    """Pusta baza: brak KPiR, zamknięcia i rejestru za 2025 r. Przychód 0 zł dałby podatnikowi
    status małego podatnika bez podstawy, więc program odmawia."""
    with pytest.raises(PodatkiError) as blad:
        deklaracja._przychod_roku_do_progu(conn, 2025)
    assert blad.value.kod == "podatki.przychod_roku_nieznany"
