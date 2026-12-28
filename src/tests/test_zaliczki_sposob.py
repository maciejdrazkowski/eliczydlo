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
from eliczydlo.podatki import deklaracja as podatki_deklaracja
from eliczydlo.podatki import maly_podatnik as podatki_maly
from eliczydlo.podatki import pit36l_xml
from eliczydlo.podatki import profil as podatki_profil
from eliczydlo.podatki import rejestr_regul
from eliczydlo.podatki import zaliczki_sposob as podatki_zaliczki
from eliczydlo.uslugi import skrzynka as uslugi_skrzynka
from eliczydlo.uslugi import zaliczki_sposob as uslugi_zaliczki
from eliczydlo.uslugi import zdarzenia_podmiotu as uslugi_zdarzenia
from eliczydlo.zlozenia import model as zlozenia_model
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
            wczesniejsza_dzialalnosc=None,
        )
    assert blad.value.kod == "podatki.zaliczki_kwartalne_niedozwolone"


def test_kwartalne_przysluguje_malemu_podatnikowi_ponizej_limitu(conn):
    # Limit 2 000 000 euro x kurs 4,2500 = 8 500 000 zl. Przychod 5 000 000 zl go nie przekracza.
    podatki_maly.zapisz_kurs(
        conn,
        rok=2026,
        kurs=Decimal("4.2500"),
        tabela="193/A/NBP/2025",
        data_publikacji=date(2025, 10, 1),
    )
    podatki_zaliczki.kwartalne_dopuszczone(
        conn,
        rok=2026,
        rok_startu=2020,
        przychod_roku_poprzedniego=Decimal("5000000"),
        wczesniejsza_dzialalnosc=None,
    )


def _kurs_2026(conn):
    # Limit małego podatnika na 2026: 2 000 000 euro x 4,2500 = 8 500 000 zł.
    podatki_maly.zapisz_kurs(
        conn,
        rok=2026,
        kurs=Decimal("4.2500"),
        tabela="193/A/NBP/2025",
        data_publikacji=date(2025, 10, 1),
    )


def test_kwartalne_w_roku_startu_bez_odpowiedzi_nie_przepuszcza_ponad_limit(conn):
    # Przychód 10 000 000 zł przekracza 8 500 000 zł, więc podatnik nie jest małym. Bez odpowiedzi o wcześniejszą
    # działalność program odmawia: nie zakłada „nie”.
    _kurs_2026(conn)
    with pytest.raises(PodatkiError) as blad:
        podatki_zaliczki.kwartalne_dopuszczone(
            conn,
            rok=2026,
            rok_startu=2026,
            przychod_roku_poprzedniego=Decimal("10000000"),
            wczesniejsza_dzialalnosc=None,
        )
    assert blad.value.kod == "podatki.zaliczki_kwartalne_brak_odpowiedzi"
    assert "wczesniejsza-dzialalnosc" in str(blad.value)


def test_kwartalne_w_roku_startu_bez_odpowiedzi_przepuszcza_malego_podatnika(conn):
    # Przychód 0 zł w roku poprzednim mieści się w limicie: zaliczki kwartalne przysługują jako małemu podatnikowi,
    # bez względu na odpowiedź o wcześniejszą działalność (przepisy liczą tę ścieżkę pierwszą).
    _kurs_2026(conn)
    podatki_zaliczki.kwartalne_dopuszczone(
        conn,
        rok=2026,
        rok_startu=2026,
        przychod_roku_poprzedniego=Decimal("0"),
        wczesniejsza_dzialalnosc=None,
    )


def test_kwartalne_w_roku_startu_z_wczesniejsza_dzialalnoscia_odmawia_ponad_limit(conn):
    # Podatnik prowadził działalność w ciągu dwóch lat przed startem i przychód 10 000 000 zł przekracza limit:
    # nie jest nowym przedsiębiorcą ani małym podatnikiem, więc odmowa.
    _kurs_2026(conn)
    with pytest.raises(PodatkiError) as blad:
        podatki_zaliczki.kwartalne_dopuszczone(
            conn,
            rok=2026,
            rok_startu=2026,
            przychod_roku_poprzedniego=Decimal("10000000"),
            wczesniejsza_dzialalnosc=True,
        )
    assert blad.value.kod == "podatki.zaliczki_kwartalne_niedozwolone"


def test_kwartalne_przysluguje_w_pierwszym_roku_dzialalnosci_bez_wczesniejszej(conn):
    # Nowy przedsiebiorca bez wczesniejszej dzialalnosci: kwartalne bez badania limitu (art. 44 ust. 3h).
    # Przychod 10 000 000 zl nie wplywa na wynik: dla nowego przedsiebiorcy bramka konczy sie przed limitem.
    podatki_zaliczki.kwartalne_dopuszczone(
        conn,
        rok=2026,
        rok_startu=2026,
        przychod_roku_poprzedniego=Decimal("10000000"),
        wczesniejsza_dzialalnosc=False,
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


def test_zaliczka_kwartalna_platna_tylko_za_ostatni_miesiac_kwartalu():
    assert podatki_zaliczki.zaliczka_platna_za_okres("kwartalne", "2026-03")
    assert not podatki_zaliczki.zaliczka_platna_za_okres("kwartalne", "2026-04")
    assert podatki_zaliczki.zaliczka_platna_za_okres("kwartalne", "2026-06")


def test_skrzynka_zaliczka_kwartalna_od_polowy_miesiaca_startu(conn):
    # Ten sam błąd co w zaległościach: sposób z 1.05 (przed startem) dałby miesięczną wpłatę w maju.
    _profil(conn, od=date(2026, 5, 15), zaliczki_sposob="kwartalne", wczesniejsza_dzialalnosc=False)
    profil = podatki_profil.obowiazujacy(conn, date(2026, 5, 15))
    cfg = SimpleNamespace(data_rozpoczecia=date(2026, 5, 15))
    assert uslugi_skrzynka._wplata_za_okres(cfg, conn, "2026-05", profil) is None


def test_zaliczka_miesieczna_platna_za_kazdy_miesiac():
    assert podatki_zaliczki.zaliczka_platna_za_okres("miesieczne", "2026-04")


def test_zaliczka_kwartalna_od_polowy_miesiaca_startu_bierze_profil_z_dnia_startu(conn):
    # Start 15.05.2026 z zaliczkami kwartalnymi. Maj nie kończy kwartału, więc zaliczki za maj nie ma.
    # Gdyby sposób brano z 1.05 (przed profilem), wyszłoby miesięczne i płatne, czyli błąd.
    _profil(conn, od=date(2026, 5, 15), zaliczki_sposob="kwartalne", wczesniejsza_dzialalnosc=False)
    sposob = podatki_deklaracja.sposob_zaliczek_za_okres(conn, "2026-05", date(2026, 5, 15))
    assert not podatki_zaliczki.zaliczka_platna_za_okres(sposob, "2026-05")
    assert podatki_zaliczki.zaliczka_platna_za_okres(sposob, "2026-06")


def test_sposob_roku_startu_w_polowie_miesiaca_nie_daje_mieszanki(conn, monkeypatch):
    # Start 15.03.2026 z zaliczkami kwartalnymi: marzec bierze profil z 15.03 (nie z 1.03, przed profilem),
    # więc cały rok ma jeden sposób i zeznanie nie odmawia.
    _profil(conn, od=date(2026, 3, 15), zaliczki_sposob="kwartalne", wczesniejsza_dzialalnosc=False)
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
    _profil(conn, od=date(2026, 1, 15), zaliczki_sposob="kwartalne", wczesniejsza_dzialalnosc=False)
    sposob = podatki_deklaracja.sposob_zaliczek_za_okres(conn, "2026-01", date(2026, 1, 15))
    assert not podatki_zaliczki.zaliczka_platna_za_okres(sposob, "2026-01")
    assert podatki_zaliczki.zaliczka_platna_za_okres(sposob, "2026-03")


def test_wplata_zaliczki_od_polowy_miesiaca_startu_nie_jest_miesieczna(conn):
    # Ta sama zasada w terminarzu i skrzynce: sposob z profilu dnia startu, nie z 1. dnia miesiąca.
    _profil(conn, od=date(2026, 1, 15), zaliczki_sposob="kwartalne", wczesniejsza_dzialalnosc=False)
    cfg = SimpleNamespace(data_rozpoczecia=date(2026, 1, 15))
    profil = podatki_profil.na_dzien_albo_brak(conn, date(2026, 1, 15))
    assert uslugi_skrzynka._wplata_za_okres(cfg, conn, "2026-01", profil) is None


def test_sposob_zaliczek_roku_czyta_profil_dnia_startu(conn, monkeypatch):
    # Start 15.03.2026 z kwartalnymi zaliczkami: 1.03 profilu nie ma. Dawny odczyt z 1. dnia dawał marzec
    # miesięczny i kwiecień kwartalny, więc rok odmawiał. Od dnia startu rok ma jeden sposób: kwartalne.
    monkeypatch.setattr(
        kpir_zamkniecie_roku, "miesiace_roku", lambda _conn, _rok: ["2026-03", "2026-04"]
    )
    _profil(conn, od=date(2026, 3, 15), zaliczki_sposob="kwartalne", wczesniejsza_dzialalnosc=False)
    _remanenty_roku_2026(conn)
    assert pit36l_xml.sposob_zaliczek_roku(conn, 2026, date(2026, 3, 15)) == "kwartalne"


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
    przychod = podatki_deklaracja._przychod_roku_do_progu(conn, 2025)
    assert przychod == Decimal("8610000.00")
    with pytest.raises(PodatkiError) as blad:
        podatki_zaliczki.kwartalne_dopuszczone(
            conn, rok=2026, rok_startu=2020, przychod_roku_poprzedniego=przychod, wczesniejsza_dzialalnosc=None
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
    assert podatki_deklaracja._przychod_roku_do_progu(conn, 2025) == Decimal("7000000")


def test_brak_danych_za_rok_poprzedni_nie_daje_zerowego_przychodu(conn):
    """Pusta baza: brak KPiR, zamknięcia i rejestru za 2025 r. i brak potwierdzenia kwotą. Przychód 0 zł dałby
    podatnikowi status małego podatnika bez podstawy, więc jest `None`, a bramka odmawia."""
    assert podatki_deklaracja._przychod_roku_do_progu(conn, 2025) is None


# --- bez ewidencji za rok poprzedni: NULL, „nie”, „tak” z kwotą albo bez niej ---------------------------


def test_bez_danych_za_2025_null_daje_brak_odpowiedzi_zanim_program_zapyta_o_przychod(conn):
    # Start 15.01.2026, baza bez KPiR, zamknięcia i rejestru za 2025, bez potwierdzenia kwotą. Odpowiedzi NULL
    # kończy się kodem braku odpowiedzi, a nie żądaniem przychodu.
    _profil(conn, od=date(2026, 1, 15), zaliczki_sposob="kwartalne")
    with pytest.raises(PodatkiError) as blad:
        podatki_deklaracja.sposob_zaliczek_za_okres(conn, "2026-03", date(2026, 1, 15))
    assert blad.value.kod == "podatki.zaliczki_kwartalne_brak_odpowiedzi"


def test_bez_danych_za_2025_nie_przepuszcza_bez_pytania_o_przychod(conn):
    _profil(conn, od=date(2026, 1, 15), zaliczki_sposob="kwartalne", wczesniejsza_dzialalnosc=False)
    assert podatki_deklaracja.sposob_zaliczek_za_okres(conn, "2026-03", date(2026, 1, 15)) == "kwartalne"


def test_bez_danych_za_2025_tak_bez_kwoty_odmawia_i_wskazuje_polecenie_zapisu(conn):
    _profil(conn, od=date(2026, 1, 15), zaliczki_sposob="kwartalne", wczesniejsza_dzialalnosc=True)
    with pytest.raises(PodatkiError) as blad:
        podatki_deklaracja.sposob_zaliczek_za_okres(conn, "2026-03", date(2026, 1, 15))
    assert blad.value.kod == "podatki.przychod_roku_nieznany"
    assert "maly-podatnik przychod zapisz --rok 2025 --kwota KWOTA" in str(blad.value)
    assert "wczesniejsza" not in str(blad.value)


def test_w_roku_po_starcie_bez_danych_komunikat_nie_radzi_odpowiedzi_nie(conn):
    # Start 2025, okres w 2026: odpowiedź „nie” nie zmienia tu niczego, więc komunikat jej nie podaje.
    _profil(conn, od=date(2025, 1, 15), zaliczki_sposob="kwartalne", wczesniejsza_dzialalnosc=True)
    with pytest.raises(PodatkiError) as blad:
        podatki_deklaracja.sposob_zaliczek_za_okres(conn, "2026-03", date(2025, 1, 15))
    assert blad.value.kod == "podatki.przychod_roku_nieznany"
    assert "wczesniejsza" not in str(blad.value)
    assert "maly-podatnik przychod zapisz --rok 2025" in str(blad.value)


def test_tak_z_kwota_ponizej_limitu_przepuszcza(conn):
    # Limit 2026 przy kursie 4,2500: 2 000 000 euro × 4,2500 = 8 500 000 zł. Przychód 2025 wpisany 5 000 000 zł.
    _kurs_2026(conn)
    _profil(conn, od=date(2026, 1, 15), zaliczki_sposob="kwartalne", wczesniejsza_dzialalnosc=True)
    podatki_maly.zapisz_przychod(conn, rok=2025, kwota=Decimal("5000000"))
    assert podatki_deklaracja.sposob_zaliczek_za_okres(conn, "2026-03", date(2026, 1, 15)) == "kwartalne"


def test_tak_z_kwota_powyzej_limitu_odmawia_z_powodem_limitu(conn):
    # Start 2025, okres w 2026: limit 2026 to 8 500 000 zł. Przychód 2025 wpisany 9 000 000 zł go przekracza.
    _kurs_2026(conn)
    _profil(conn, od=date(2025, 1, 15), zaliczki_sposob="kwartalne", wczesniejsza_dzialalnosc=True)
    podatki_maly.zapisz_przychod(conn, rok=2025, kwota=Decimal("9000000"))
    with pytest.raises(PodatkiError) as blad:
        podatki_deklaracja.sposob_zaliczek_za_okres(conn, "2026-03", date(2025, 1, 15))
    assert blad.value.kod == "podatki.zaliczki_kwartalne_niedozwolone"
    assert "przekracza limit" in str(blad.value)


@pytest.mark.parametrize("kwota", [Decimal("-1"), Decimal("NaN"), Decimal("Infinity")])
def test_przychod_ujemny_albo_nieskonczony_odmawia_przed_zapisem(conn, kwota):
    with pytest.raises(NieprawidloweDaneError) as blad:
        podatki_maly.zapisz_przychod(conn, rok=2025, kwota=kwota)
    assert blad.value.kod == "podatki.maly_podatnik_przychod_nieprawidlowy"
    assert podatki_maly.przychod_potwierdzony(conn, 2025) is None


def test_przychod_ponizej_ewidencji_odmawia_zapisu(conn):
    # Raport kasy za 2025 r. w bazie: 8 610 000 zł brutto wchodzi do limitu. Wpisane 5 000 000 zł jest niższe, więc
    # nic nie zostaje zapisane, a odmowa podaje obie kwoty.
    _profil(conn, od=date(2020, 1, 1))
    conn.execute(
        "INSERT INTO rejestr_vat_raport_kasy (okres, dowod_sprzedazy, data_raportu, stawka, brutto, netto, "
        "podatek, k_19, k_20) VALUES ('2025-06', 'RO/2025/0001', '2025-06-10', '23', '8610000.00', "
        "'7000000.00', '1610000.00', '7000000.00', '1610000.00')"
    )
    conn.commit()
    with pytest.raises(PodatkiError) as blad:
        podatki_maly.zapisz_przychod(conn, rok=2025, kwota=Decimal("5000000"))
    assert blad.value.kod == "podatki.maly_podatnik_przychod_ponizej_ewidencji"
    assert "Wpisana kwota 5000000,00 zł" in str(blad.value)
    assert "8610000,00 zł" in str(blad.value)
    assert podatki_maly.przychod_potwierdzony(conn, 2025) is None


# --- bramka art. 22k ust. 11 jest w jednym miejscu: silnik, terminarz, zaległości i zeznania czytają ją stąd ---


def test_bramka_odmawia_kwartalnych_w_roku_startu_bez_odpowiedzi(conn, monkeypatch):
    # Przychód roku poprzedniego 10 000 000 zł przekracza limit, więc bez odpowiedzi o wcześniejszej działalności
    # program odmawia i nie zakłada „nie”.
    _kurs_2026(conn)
    monkeypatch.setattr(podatki_deklaracja, "_przychod_roku_do_progu", lambda _conn, _rok: Decimal("10000000"))
    _profil(conn, od=date(2026, 1, 15), zaliczki_sposob="kwartalne")
    with pytest.raises(PodatkiError) as blad:
        podatki_deklaracja.sposob_zaliczek_za_okres(conn, "2026-03", date(2026, 1, 15))
    assert blad.value.kod == "podatki.zaliczki_kwartalne_brak_odpowiedzi"


def test_skrzynka_kwartalna_bez_odpowiedzi_daje_odmowe_zamiast_terminu(conn, monkeypatch):
    # Wpłata kwartalna za III kwartał 2026 płatna 20.10.2026. Bez odpowiedzi program nie podaje ani terminu,
    # ani kwoty kwartalnej: zwraca powód odmowy.
    _kurs_2026(conn)
    monkeypatch.setattr(podatki_deklaracja, "_przychod_roku_do_progu", lambda _conn, _rok: Decimal("10000000"))
    pid = _profil(conn, zaliczki_sposob="kwartalne")
    cfg = SimpleNamespace(data_rozpoczecia=date(2026, 1, 1), data_zakonczenia=None)
    terminy, brak, odmowa = uslugi_skrzynka._wplaty_pit_i_ryczaltu(cfg, conn, date(2026, 9, 1))
    assert terminy == []
    assert brak is None
    assert odmowa is not None
    assert odmowa.blad.kod == "podatki.zaliczki_kwartalne_brak_odpowiedzi"
    assert odmowa.profil.id == pid
    # Naprawa wskazuje popraw z numerem tego profilu i odpowiedzią, a nie `profil zapisz`, które nie nakłada się na profil.
    pozycja = uslugi_skrzynka._brak_sposobu_zaliczek(odmowa)
    assert pozycja.naprawa == (
        f"python -m eliczydlo podatki profil popraw --id {pid} --wczesniejsza-dzialalnosc <tak|nie>"
    )


def test_skrzynka_w_marcu_bez_kursu_na_rok_nastepny_nie_pokazuje_odmowy(conn, monkeypatch):
    # Mały podatnik z kwartalnym sposobem, kurs potwierdzony tylko na 2026. Najbliższa wpłata kwartalna, za marzec
    # z terminem 20.04.2026, jest poprawna. Od stycznia 2027 bramka odmawia bez kursu, ale ta odmowa nie należy
    # do najbliższego terminu, więc skrzynka jej nie pokazuje.
    _kurs_2026(conn)
    monkeypatch.setattr(podatki_deklaracja, "_przychod_roku_do_progu", lambda _conn, _rok: Decimal("10000"))
    _profil(conn, zaliczki_sposob="kwartalne")
    cfg = SimpleNamespace(data_rozpoczecia=date(2025, 1, 1), data_zakonczenia=None)

    terminy, brak, odmowa = uslugi_skrzynka._wplaty_pit_i_ryczaltu(cfg, conn, date(2026, 3, 1))

    assert odmowa is None
    assert brak is None
    assert [termin.data for termin in terminy] == [date(2026, 4, 20)]


# --- stary profil bez wyłączeń art. 113 i metody kasowej przyjmuje samą odpowiedź o wcześniejszej działalności ---


def _stary_profil_zwolniony_kwartalny(conn) -> int:
    # Zapis sprzed pytania nie wymagał wyłączeń art. 113 ani metody kasowej, więc wiersz ma je puste.
    pid = _profil(
        conn, od=date(2026, 3, 15), status_vat="zwolniony", czestotliwosc_jpk="kwartalna", wylaczenia_art113=()
    )
    conn.execute("UPDATE profil_podatkowy SET wylaczenia_art113 = NULL, metoda_kasowa = NULL WHERE id = ?", (pid,))
    conn.commit()
    return pid


def test_korekta_samej_odpowiedzi_przechodzi_w_starym_profilu_z_pustymi_polami(conn):
    pid = _stary_profil_zwolniony_kwartalny(conn)
    pola = "SELECT wylaczenia_art113, metoda_kasowa FROM profil_podatkowy WHERE id = ?"
    assert tuple(conn.execute(pola, (pid,)).fetchone()) == (None, None)

    _korekta(
        conn, pid, status_vat="zwolniony", czestotliwosc_jpk="kwartalna", wczesniejsza_dzialalnosc=False
    )

    assert _odpowiedz_w_wierszu(conn, pid) == 0
    assert tuple(conn.execute(pola, (pid,)).fetchone()) == (None, None)


def test_korekta_z_inna_zmiana_w_starym_profilu_nadal_zada_pol(conn):
    # Zmiana urzędu to nie tylko odpowiedź, więc pełne sprawdzenie profilu działa jak dotąd: brak odpowiedzi
    # o wyłączenia art. 113 przy statusie zwolnionym odmawia i zostawia wiersz bez zmian.
    pid = _stary_profil_zwolniony_kwartalny(conn)
    with pytest.raises(NieprawidloweDaneError) as blad:
        _korekta(
            conn,
            pid,
            status_vat="zwolniony",
            czestotliwosc_jpk="kwartalna",
            nazwa_urzedu="Inny Urząd",
            wczesniejsza_dzialalnosc=False,
        )
    assert blad.value.kod == "podatki.profil.brak_odpowiedzi_art113"
    assert _odpowiedz_w_wierszu(conn, pid) is None


# --- komunikat odmowy wskazuje zmianę od nowego roku przez zaplanuj-zmiane, a popraw tylko dla błędnego wpisu ---


def test_odmowa_po_starcie_wskazuje_zaplanuj_zmiane_od_nowego_roku(conn):
    _kurs_2026(conn)
    with pytest.raises(PodatkiError) as blad:
        podatki_zaliczki.kwartalne_dopuszczone(
            conn,
            rok=2026,
            rok_startu=2020,
            przychod_roku_poprzedniego=Decimal("10000000"),
            wczesniejsza_dzialalnosc=None,
        )
    assert blad.value.kod == "podatki.zaliczki_kwartalne_niedozwolone"
    komunikat = str(blad.value)
    assert "`podatki profil zaplanuj-zmiane --od 2026-01-01 --zaliczki miesieczne`" in komunikat
    # Pominięte pola bierze zastępowany profil, więc komunikat nie wymaga kompletu pól.
    assert "--forma-opodatkowania" not in komunikat
    assert "popraw --zaliczki" not in komunikat


def test_odmowa_w_roku_startu_wskazuje_popraw_z_id_i_kompletem_pol(conn):
    _kurs_2026(conn)
    with pytest.raises(PodatkiError) as blad:
        podatki_zaliczki.kwartalne_dopuszczone(
            conn,
            rok=2026,
            rok_startu=2026,
            przychod_roku_poprzedniego=Decimal("10000000"),
            wczesniejsza_dzialalnosc=True,
        )
    assert blad.value.kod == "podatki.zaliczki_kwartalne_niedozwolone"
    komunikat = str(blad.value)
    assert "`podatki profil popraw --id N --zaliczki miesieczne`" in komunikat
    assert "zaplanuj-zmiane" not in komunikat


def test_brak_odpowiedzi_bez_profilu_podaje_popraw_z_symbolem_n(conn):
    _kurs_2026(conn)
    with pytest.raises(PodatkiError) as blad:
        podatki_zaliczki.kwartalne_dopuszczone(
            conn, rok=2026, rok_startu=2026, przychod_roku_poprzedniego=Decimal("10000000"), wczesniejsza_dzialalnosc=None
        )
    assert blad.value.kod == "podatki.zaliczki_kwartalne_brak_odpowiedzi"
    komunikat = str(blad.value)
    assert "`podatki profil popraw --id N --wczesniejsza-dzialalnosc tak|nie` (N podaje `podatki profil pokaz`)" in komunikat
    # Sama odpowiedź wystarcza: korekta bierze resztę z profilu, więc komunikat nie wymaga kompletu pól.
    assert "--forma-opodatkowania" not in komunikat


def test_brak_odpowiedzi_podaje_numer_i_daty_profilu_w_ktorym_jej_brakuje(conn):
    """Odpowiedź o wcześniejszą działalność jest per profil, więc odmowa nazywa profil, któremu brakuje odpowiedzi,
    a polecenie ma jego numer. Liczby: profil kwartalny od 2026-01-01 bez końca, odpowiedź NULL, odmowa za rok 2026."""
    _kurs_2026(conn)
    pid = podatki_profil.zapisz(
        conn, obowiazuje_od=date(2026, 1, 1), obowiazuje_do=None, forma_opodatkowania="liniowy",
        status_vat="czynny", czestotliwosc_jpk="kwartalna", kod_urzedu_skarbowego="1435",
        nazwa_urzedu="Urząd Skarbowy Testowy", adres_urzedu="ul. Testowa 1", metoda_kasowa=False,
    )
    profil = podatki_profil.na_dzien_albo_brak(conn, date(2026, 3, 15))

    with pytest.raises(PodatkiError) as blad:
        podatki_zaliczki.kwartalne_dopuszczone(
            conn, rok=2026, rok_startu=2026, przychod_roku_poprzedniego=Decimal("10000000"),
            wczesniejsza_dzialalnosc=None, profil=profil,
        )

    komunikat = str(blad.value)
    assert blad.value.kod == "podatki.zaliczki_kwartalne_brak_odpowiedzi"
    assert f"Brakuje jej: profil nr {pid} od 2026-01-01 bez końca" in komunikat
    assert f"`podatki profil popraw --id {pid} --wczesniejsza-dzialalnosc tak|nie`" in komunikat
    assert "N podaje" not in komunikat


# --- jedno brzmienie pytania o wcześniejszą działalność w komunikacie braku odpowiedzi ---


def test_komunikat_braku_odpowiedzi_nosi_pytanie_w_jednym_brzmieniu(conn):
    with pytest.raises(PodatkiError) as blad:
        podatki_zaliczki.kwartalne_dopuszczone(
            conn, rok=2026, rok_startu=2026, przychod_roku_poprzedniego=None, wczesniejsza_dzialalnosc=None
        )
    assert blad.value.kod == "podatki.zaliczki_kwartalne_brak_odpowiedzi"
    assert (
        "Czy w roku rozpoczęcia działalności albo w dwóch latach przed nim podatnik prowadził inną, "
        "wcześniejszą niż rozpoczynana, działalność gospodarczą samodzielnie albo jako wspólnik spółki "
        "niebędącej osobą prawną, także małżonek, jeżeli istniała wspólność majątkowa (art. 22k ust. 11 ustawy o PIT)"
    ) in str(blad.value)


# --- korekta odpowiedzi o wcześniejszej działalności (profil.popraw) ---------------------


def _korekta(conn, pid: int, **nadpisz) -> None:
    """Korekta w miejscu z polami, które wypełnia okno i strona; reszta zostaje jak była zapisana."""
    pola = dict(
        profil_id=pid,
        forma_opodatkowania="liniowy",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="1435",
        nazwa_urzedu="Urząd Skarbowy Warszawa-Śródmieście",
        adres_urzedu="ul. Marszałkowska 100/102",
    )
    pola.update(nadpisz)
    podatki_profil.popraw(conn, **pola)


def _odpowiedz_w_wierszu(conn, pid: int) -> int | None:
    wartosc = conn.execute("SELECT wczesniejsza_dzialalnosc FROM profil_podatkowy WHERE id = ?", (pid,)).fetchone()[0]
    return None if wartosc is None else int(wartosc)


def test_korekta_z_braku_odpowiedzi_na_nie_otwiera_kwartalne(conn):
    # Profil kwartalny w roku startu bez odpowiedzi: bramka odmawia. Korekta „nie” zapisuje 0 w wierszu
    # i bramka przechodzi, bo nowy przedsiębiorca nie ma badania limitu.
    pid = _profil(conn, od=date(2026, 3, 15), zaliczki_sposob="kwartalne")
    with pytest.raises(PodatkiError) as blad:
        podatki_deklaracja.sposob_zaliczek_za_okres(conn, "2026-03", date(2026, 3, 15))
    assert blad.value.kod == "podatki.zaliczki_kwartalne_brak_odpowiedzi"

    _korekta(conn, pid, wczesniejsza_dzialalnosc=False)

    assert _odpowiedz_w_wierszu(conn, pid) == 0
    assert podatki_deklaracja.sposob_zaliczek_za_okres(conn, "2026-03", date(2026, 3, 15)) == "kwartalne"


# --- przychód potwierdzony a ewidencja (CR1, CR2) --------------------------------------------------------


def test_potwierdzone_9_mln_z_kosztem_w_kpir_nadal_odmawia_kwartalnych(conn):
    # Człowiek potwierdza 9 000 000 zł za 2025 r., a potem w KPiR pojawia się jeden koszt tego roku. Ewidencja
    # jest wtedy niższa od potwierdzenia, a do limitu wchodzi większa z kwot, więc kwartalne dalej odmawia.
    _profil(conn, od=date(2020, 1, 1), zaliczki_sposob="kwartalne")
    _kurs_2026(conn)
    podatki_maly.zapisz_przychod(conn, rok=2025, kwota=Decimal("9000000"))
    kpir_model.zapisz_remanent_poczatkowy(conn, rok=2025, data_spisu=date(2025, 1, 1), wartosc=Decimal("0"))
    kpir_model.zaksieguj_roznice_kursowa(
        conn,
        rok=2025,
        miesiac="2025-06",
        data_zdarzenia=date(2025, 6, 10),
        numer_dowodu="RK/2025/1",
        opis="Koszt za 2025 r.",
        kol10=Decimal("0"),
        kol15=Decimal("1000.00"),
    )
    assert podatki_deklaracja._przychod_roku_do_progu(conn, 2025) == Decimal("9000000")
    with pytest.raises(PodatkiError) as blad:
        podatki_deklaracja.sposob_zaliczek_za_okres(conn, "2026-03", date(2020, 1, 1))
    assert blad.value.kod == "podatki.zaliczki_kwartalne_niedozwolone"
    assert "9000000,00 zł, pochodzi z wpisu ręcznego" in str(blad.value)
    assert "maly-podatnik przychod zapisz --rok 2025 --kwota KWOTA" in str(blad.value)


def test_odmowa_z_ewidencji_mowi_ze_zrodlo_to_ewidencja(conn):
    # Raport kasy za 2025 r. (8 610 000 zł brutto) przekracza limit 8 500 000 zł przy kursie 4,2500. Odmowa
    # podaje ewidencję jako źródło i mówi, że potwierdzenie kwotą tego nie zmniejszy.
    _profil(conn, od=date(2020, 1, 1), zaliczki_sposob="kwartalne")
    _kurs_2026(conn)
    conn.execute(
        "INSERT INTO rejestr_vat_raport_kasy (okres, dowod_sprzedazy, data_raportu, stawka, brutto, netto, "
        "podatek, k_19, k_20) VALUES ('2025-06', 'RO/2025/0001', '2025-06-10', '23', '8610000.00', "
        "'7000000.00', '1610000.00', '7000000.00', '1610000.00')"
    )
    with pytest.raises(PodatkiError) as blad:
        podatki_deklaracja.sposob_zaliczek_za_okres(conn, "2026-03", date(2020, 1, 1))
    assert blad.value.kod == "podatki.zaliczki_kwartalne_niedozwolone"
    assert "8610000,00 zł, pochodzi z ewidencji" in str(blad.value)
    assert "nie zmniejszy" in str(blad.value)


def test_zawyzone_potwierdzenie_obnizasz_do_ewidencji_nie_nizej(conn):
    # Potwierdzenie 9 000 000 zł jest za wysokie. Można je obniżyć do ewidencji 8 610 000 zł, ale nie niżej.
    _profil(conn, od=date(2020, 1, 1))
    conn.execute(
        "INSERT INTO rejestr_vat_raport_kasy (okres, dowod_sprzedazy, data_raportu, stawka, brutto, netto, "
        "podatek, k_19, k_20) VALUES ('2025-06', 'RO/2025/0001', '2025-06-10', '23', '8610000.00', "
        "'7000000.00', '1610000.00', '7000000.00', '1610000.00')"
    )
    podatki_maly.zapisz_przychod(conn, rok=2025, kwota=Decimal("9000000"))
    podatki_maly.zapisz_przychod(conn, rok=2025, kwota=Decimal("8610000"))
    assert podatki_maly.przychod_potwierdzony(conn, 2025) == Decimal("8610000")
    with pytest.raises(PodatkiError) as blad:
        podatki_maly.zapisz_przychod(conn, rok=2025, kwota=Decimal("8609999"))
    assert blad.value.kod == "podatki.maly_podatnik_przychod_ponizej_ewidencji"
    assert podatki_maly.przychod_potwierdzony(conn, 2025) == Decimal("8610000")


def test_korekta_tak_na_nie_zdejmuje_odmowe_kwartalnych(conn):
    # „Tak” w roku startu wymaga przychodu roku poprzedniego, którego w tej bazie nie ma. Korekta na „nie”
    # zdejmuje ten wymóg bez przychodu.
    pid = _profil(conn, od=date(2026, 3, 15), zaliczki_sposob="kwartalne", wczesniejsza_dzialalnosc=True)
    with pytest.raises(PodatkiError) as blad:
        podatki_deklaracja.sposob_zaliczek_za_okres(conn, "2026-03", date(2026, 3, 15))
    assert blad.value.kod == "podatki.przychod_roku_nieznany"

    _korekta(conn, pid, wczesniejsza_dzialalnosc=False)

    assert _odpowiedz_w_wierszu(conn, pid) == 0
    assert podatki_deklaracja.sposob_zaliczek_za_okres(conn, "2026-03", date(2026, 3, 15)) == "kwartalne"


def test_korekta_odpowiedzi_przechodzi_po_zlozonym_jpk_a_zmiana_pola_z_pliku_odmawia(conn):
    # Złożony JPK_V7M za okres profilu niesie formę i urząd, a nie odpowiedź o wcześniejszej działalności.
    # Zmiana urzędu za ten okres nadal odmawia i zostawia wiersz bez zmian; sama odpowiedź przechodzi.
    pid = _profil(conn, od=date(2026, 3, 15), zaliczki_sposob="kwartalne")
    zlozenia_model.zapisz(
        conn, kanal="inny", rodzaj="JPK_V7M", zlozono="2026-04-25", status="przyjete", okres="2026-03"
    )

    with pytest.raises(PodatkiError) as blad:
        _korekta(conn, pid, nazwa_urzedu="Inny Urząd")
    assert blad.value.kod == "podatki.profil.okres_zlozony"
    assert _odpowiedz_w_wierszu(conn, pid) is None

    # Zmiana nazwy urzędu i odpowiedzi w jednej korekcie po złożeniu: pole z pliku odmawia całej korekty,
    # więc odpowiedź też nie zostaje zapisana.
    with pytest.raises(PodatkiError) as blad:
        _korekta(conn, pid, nazwa_urzedu="Inny Urząd", wczesniejsza_dzialalnosc=False)
    assert blad.value.kod == "podatki.profil.okres_zlozony"
    assert _odpowiedz_w_wierszu(conn, pid) is None
    assert conn.execute("SELECT nazwa_urzedu FROM profil_podatkowy WHERE id = ?", (pid,)).fetchone()[0] == (
        "Urząd Skarbowy Warszawa-Śródmieście"
    )

    _korekta(conn, pid, wczesniejsza_dzialalnosc=False)

    assert _odpowiedz_w_wierszu(conn, pid) == 0
    assert podatki_deklaracja.sposob_zaliczek_za_okres(conn, "2026-03", date(2026, 3, 15)) == "kwartalne"


def test_kwota_z_tekstu_z_kropka_tysiecy_odmawia_zamiast_dzielic(conn):
    """„120.000” to 120 000 zł, a nie 120 zł: `kwota_z_tekstu` oddaje odmowę `parsuj_kwote` z kodem
    `uslugi.kwota_nieprawidlowa`. Ręcznie: zapis z kropką tysięcy nie może dać 120. Dziś daje Decimal('120')."""
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_zaliczki.kwota_z_tekstu("120.000")
    assert blad.value.kod == "uslugi.kwota_nieprawidlowa"


def test_kwota_z_tekstu_z_spacja_tysiecy_i_przecinkiem(conn):
    """„1 500,00” to 1500 zł. Ręcznie: spacja to separator tysięcy, przecinek to część dziesiętna."""
    assert uslugi_zaliczki.kwota_z_tekstu("1 500,00") == Decimal("1500.00")


def test_kwota_grosze_z_kropka_tysiecy_odmawia_z_nazwa_pola(conn):
    """„1.000” opłaty to 1000 zł (100 000 gr), nie 100 gr. Dziś `kwota_grosze` daje 100 groszy.
    Odmowa niesie kod `podmiot.zle_dane`."""
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_zdarzenia.kwota_grosze("1.000", "opłaty")
    assert blad.value.kod == "podmiot.zle_dane"
    assert "opłaty" in str(blad.value)


def test_kwota_grosze_z_przecinkiem_w_groszach(conn):
    """„5000,50” kapitał to 5000,50 zł, czyli 500050 gr. Ręcznie: 5000,50 × 100 = 500050."""
    assert uslugi_zdarzenia.kwota_grosze("5000,50", "kapitał") == 500050
