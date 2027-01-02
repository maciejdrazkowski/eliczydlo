"""Podatki lokalne: wpis za rok w gminie, raty, zapłaty, koniec obowiązku i zobowiązania.

Wartości w testach pochodzą z tabeli przykładów L-01 do L-25 w opisie kroku N10-1-7, a przypadek spóźniony liczy
się ręcznie w komentarzu przy teście. Stan prawny i zegar testowy są te same co w pozostałych testach rdzenia.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.moduly.ordynacja import usluga as ordynacja_usluga
from eliczydlo.moduly.ordynacja.dane_decyzja import NosicielRat
from eliczydlo.moduly.rdzen import usluga as rdzen_usluga
from eliczydlo.moduly.rdzen.dane_podatek_lokalny import (
    CofnijZaplateLokalna,
    DokumentLokalny,
    PodatekLokalny,
    PokazLokalne,
    PoprawPodatekLokalny,
    RataPodatku,
    WycofajPodatekLokalny,
    ZakonczPodatekLokalny,
    ZapiszPodatekLokalny,
    ZaplacRateLokalna,
    CofnijKoniecLokalnego,
)
from eliczydlo.moduly.rdzen.usluga_podatek_lokalny import (
    UWAGA_DT1,
    braki,
    cofnij_koniec,
    cofnij_zaplate,
    podatki_lokalne,
    popraw,
    zakoncz,
    zapisz,
    zaplac_rate,
    wycofaj,
    zobowiazania_raty_lokalne,
)
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.zobowiazanie import Zobowiazanie
from eliczydlo.silnik.baza.chwila import chwila_utc  # noqa: F401  (czytelność: format zapisu chwili jak w bazie)
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

CHWILA = "2026-12-31T22:30:00.000Z"
ROK_2026 = Okres(date(2026, 1, 1), date(2026, 12, 31))


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    polaczenie = baza_testowa(tmp_path / "podatek_lokalny.sqlite")
    yield polaczenie
    polaczenie.close()


def _cztery_raty(rok: int, kwota: str = "250.00") -> tuple[RataPodatku, ...]:
    # Terminy z przykładów: 15 marca, 15 maja, 15 września i 15 listopada.
    return tuple(RataPodatku(date(rok, miesiac, 15), Decimal(kwota)) for miesiac in (3, 5, 9, 11))


def _zapisz(
    k: Kontekst,
    *,
    rok: int = 2025,
    gmina: str = "Łódź",
    podatek: PodatekLokalny = PodatekLokalny.NIERUCHOMOSCI,
    dokument: DokumentLokalny = DokumentLokalny.DECYZJA,
    kwota: Decimal = Decimal("1000.00"),
    raty: tuple[RataPodatku, ...] | None = None,
) -> int:
    wynik = zapisz(
        k,
        ZapiszPodatekLokalny(
            podatek=podatek,
            rok=rok,
            dokument=dokument,
            gmina=gmina,
            kwota=kwota,
            raty=_cztery_raty(rok) if raty is None else raty,
        ),
    )
    return wynik.id


def _zobowiazanie(k: Kontekst, wpis_id: int, nr: int, okres: Okres) -> Zobowiazanie:
    for zobowiazanie in zobowiazania_raty_lokalne(k, okres):
        if zobowiazanie.encja_id == f"{wpis_id}:{nr}":
            return zobowiazanie
    raise AssertionError(f"Brak zobowiązania dla raty {nr} wpisu {wpis_id}.")


def _odmowa_kod(wywolanie: object) -> str:
    # Pomocnicze do testów: wywołanie zgłasza `Odmowa`, a test sprawdza jej kod.
    raise NotImplementedError(str(wywolanie))


def test_l01_wpis_i_cztery_raty(conn: sqlite3.Connection) -> None:
    k = kontekst_testowy(conn)
    wpis_id = _zapisz(k)
    raty = ordynacja_usluga.raty(k, NosicielRat.PODATEK_LOKALNY, wpis_id)
    assert [(r.nr, r.kwota) for r in raty] == [(1, Decimal("250.00")), (2, Decimal("250.00")), (3, Decimal("250.00")), (4, Decimal("250.00"))]
    wpisy = podatki_lokalne(k, PokazLokalne(2025))
    assert [(w.podatek, w.dokument, w.kwota) for w in wpisy.wiersze] == [
        (PodatekLokalny.NIERUCHOMOSCI, DokumentLokalny.DECYZJA, Decimal("1000.00"))
    ]


def test_l02_ta_sama_gmina_z_innymi_znakami_to_odmowa(conn: sqlite3.Connection) -> None:
    k = kontekst_testowy(conn)
    _zapisz(k, gmina="Łódź")
    with pytest.raises(Odmowa) as blad:
        _zapisz(k, gmina="  łódź   ")
    assert blad.value.kod == "rdzen.lokalny_juz_jest"


def test_l03_ta_sama_podatek_i_rok_inna_gmina_to_drugi_wpis(conn: sqlite3.Connection) -> None:
    k = kontekst_testowy(conn)
    _zapisz(k, gmina="Łódź")
    _zapisz(k, gmina="Kraków")
    assert len(podatki_lokalne(k, PokazLokalne(2025)).wiersze) == 2


def test_l04_suma_rat_rozna_od_kwoty_to_odmowa(conn: sqlite3.Connection) -> None:
    k = kontekst_testowy(conn)
    raty = (RataPodatku(date(2025, 3, 15), Decimal("249.99")),) + _cztery_raty(2025)[1:]
    with pytest.raises(Odmowa) as blad:
        _zapisz(k, raty=raty, kwota=Decimal("1000.00"))
    assert blad.value.kod == "rdzen.lokalny_suma"


def test_l05_termin_w_roku_poprzednim_to_odmowa(conn: sqlite3.Connection) -> None:
    k = kontekst_testowy(conn)
    raty = (RataPodatku(date(2026, 1, 15), Decimal("1000.00")),)
    with pytest.raises(Odmowa) as blad:
        _zapisz(k, rok=2025, raty=raty)
    assert blad.value.kod == "rdzen.lokalny_termin"


def test_l06_bez_rat_to_odmowa(conn: sqlite3.Connection) -> None:
    k = kontekst_testowy(conn)
    with pytest.raises(Odmowa) as blad:
        _zapisz(k, raty=())
    assert blad.value.kod == "rdzen.lokalny_brak_rat"


def test_l06_rok_1999_to_odmowa(conn: sqlite3.Connection) -> None:
    k = kontekst_testowy(conn)
    with pytest.raises(Odmowa) as blad:
        _zapisz(k, rok=1999, raty=(RataPodatku(date(1999, 3, 15), Decimal("1000.00")),))
    assert blad.value.kod == "rdzen.lokalny_rok"


def test_l07_rata_w_niedziele_ma_dzien_ustawowy_i_przesuniety(conn: sqlite3.Connection) -> None:
    # 15.03.2026 to niedziela, więc termin przesuwa się na 16.03.2026.
    k = kontekst_testowy(conn)
    wpis_id = _zapisz(k, rok=2026, raty=(RataPodatku(date(2026, 3, 15), Decimal("1000.00")),))
    zobowiazanie = _zobowiazanie(k, wpis_id, 1, Okres(date(2026, 3, 1), date(2026, 3, 31)))
    assert (zobowiazanie.termin.dzien_ustawowy, zobowiazanie.termin.dzien) == (date(2026, 3, 15), date(2026, 3, 16))


def test_l08_zaplata_czesciowa_zostawia_reszte(conn: sqlite3.Connection) -> None:
    # Wpłata 10.03.2026 przed terminem 16.03.2026, więc odsetki nie powstają.
    k = kontekst_testowy(conn)
    wpis_id = _zapisz(k, rok=2026)
    zaplac_rate(k, ZaplacRateLokalna(wpis_id, 1, date(2026, 3, 10), Decimal("100.00")))
    zobowiazanie = _zobowiazanie(k, wpis_id, 1, ROK_2026)
    assert (zobowiazanie.kwota, zobowiazanie.zostalo, zobowiazanie.zalatwiono) == (
        Decimal("250.00"),
        Decimal("150.00"),
        None,
    )


def test_l09_doplata_w_terminie_zalatwia_rate(conn: sqlite3.Connection) -> None:
    k = kontekst_testowy(conn)
    wpis_id = _zapisz(k, rok=2026)
    zaplac_rate(k, ZaplacRateLokalna(wpis_id, 1, date(2026, 3, 10), Decimal("100.00")))
    zaplac_rate(k, ZaplacRateLokalna(wpis_id, 1, date(2026, 3, 16), Decimal("150.00")))
    zobowiazanie = _zobowiazanie(k, wpis_id, 1, ROK_2026)
    assert (zobowiazanie.zostalo, zobowiazanie.zalatwiono) == (Decimal("0"), date(2026, 3, 16))


def test_l10_cofniecie_obu_zaplat_przywraca_rate(conn: sqlite3.Connection) -> None:
    k = kontekst_testowy(conn)
    wpis_id = _zapisz(k, rok=2026)
    pierwsza = zaplac_rate(k, ZaplacRateLokalna(wpis_id, 1, date(2026, 3, 10), Decimal("100.00"))).id
    druga = zaplac_rate(k, ZaplacRateLokalna(wpis_id, 1, date(2026, 3, 16), Decimal("150.00"))).id
    cofnij_zaplate(k, CofnijZaplateLokalna(pierwsza, "Pomyłka w kwocie."))
    cofnij_zaplate(k, CofnijZaplateLokalna(druga, "Pomyłka w dacie."))
    zobowiazanie = _zobowiazanie(k, wpis_id, 1, ROK_2026)
    assert (zobowiazanie.zostalo, zobowiazanie.zalatwiono) == (Decimal("250.00"), None)


def test_l11_opłacony_wpis_nie_da_sie_wycofac_a_po_cofnieciu_zaplaty_tak(conn: sqlite3.Connection) -> None:
    k = kontekst_testowy(conn)
    wpis_id = _zapisz(k, rok=2026)
    wplata_id = zaplac_rate(k, ZaplacRateLokalna(wpis_id, 1, date(2026, 3, 10), Decimal("100.00"))).id
    with pytest.raises(Odmowa) as blad:
        wycofaj(k, WycofajPodatekLokalny(wpis_id, "Zły rok."))
    assert blad.value.kod == "rdzen.lokalny_zaplacony"
    cofnij_zaplate(k, CofnijZaplateLokalna(wplata_id, "Pomyłka."))
    wycofaj(k, WycofajPodatekLokalny(wpis_id, "Zły rok."))
    assert podatki_lokalne(k, PokazLokalne(2026)).wiersze == ()
    assert ordynacja_usluga.raty(k, NosicielRat.PODATEK_LOKALNY, wpis_id) == ()


def test_l12_wpis_pod_zlym_rokiem_wycofany_i_zapisany_dobrze(conn: sqlite3.Connection) -> None:
    k = kontekst_testowy(conn)
    zly = _zapisz(k, rok=2024)
    wycofaj(k, WycofajPodatekLokalny(zly, "Zły rok."))
    _zapisz(k, rok=2025)
    assert podatki_lokalne(k, PokazLokalne(2024)).wiersze == ()
    assert len(podatki_lokalne(k, PokazLokalne(2025)).wiersze) == 1


def test_l13_brak_za_nastepny_rok_bez_konca(conn: sqlite3.Connection) -> None:
    k = kontekst_testowy(conn)
    _zapisz(k, rok=2026)
    wynik = braki(k, 2027)
    assert [(b.podatek, b.gmina, b.rok) for b in wynik] == [(PodatekLokalny.NIERUCHOMOSCI, "Łódź", 2027)]


def test_l14_koniec_w_grudniu_usuwa_brak_za_nastepny_rok(conn: sqlite3.Connection) -> None:
    k = kontekst_testowy(conn)
    _zapisz(k, rok=2026)
    zakoncz(k, ZakonczPodatekLokalny(PodatekLokalny.NIERUCHOMOSCI, "Łódź", date(2026, 12, 31)))
    assert braki(k, 2027) == ()


def test_l15_koniec_w_lutym_usuwa_brak_za_2028_nie_za_2027(conn: sqlite3.Connection) -> None:
    k = kontekst_testowy(conn)
    _zapisz(k, rok=2026)
    zakoncz(k, ZakonczPodatekLokalny(PodatekLokalny.NIERUCHOMOSCI, "Łódź", date(2027, 2, 28)))
    assert [b.rok for b in braki(k, 2027)] == [2027]
    assert braki(k, 2028) == ()


def test_l16_nowy_wpis_po_koncu_przywraca_przypomnienia(conn: sqlite3.Connection) -> None:
    k = kontekst_testowy(conn)
    _zapisz(k, rok=2026)
    zakoncz(k, ZakonczPodatekLokalny(PodatekLokalny.NIERUCHOMOSCI, "Łódź", date(2026, 12, 31)))
    _zapisz(k, rok=2028)
    assert [b.rok for b in braki(k, 2029)] == [2029]


def test_l17_cofniecie_konca_przywraca_brak(conn: sqlite3.Connection) -> None:
    k = kontekst_testowy(conn)
    _zapisz(k, rok=2026)
    koniec = zakoncz(k, ZakonczPodatekLokalny(PodatekLokalny.NIERUCHOMOSCI, "Łódź", date(2026, 12, 31)))
    assert braki(k, 2027) == ()
    cofnij_koniec(k, CofnijKoniecLokalnego(koniec.id, "Koniec wpisany omyłkowo."))
    assert [b.rok for b in braki(k, 2027)] == [2027]


def test_l18_wiersz_bez_gminy_znika_po_wpisie_tego_podatku(conn: sqlite3.Connection) -> None:
    # Wiersz przeniesiony ze starego programu ma gminę NULL; zwykły zapis tej gminy go nie wycisza.
    k = kontekst_testowy(conn)
    conn.execute(
        "INSERT INTO podatek_lokalny (podatek, rok, dokument, gmina, kwota_gr, utworzono) "
        "VALUES ('nieruchomosci', 2026, 'decyzja', NULL, 100000, ?)",
        (CHWILA,),
    )
    assert [(b.gmina, b.rok) for b in braki(k, 2027)] == [(None, 2027)]
    _zapisz(k, rok=2027, gmina="Kraków")
    assert braki(k, 2027) == ()


def test_l19_spolka_zoo_deklaracja_srodki_transportowe(conn: sqlite3.Connection) -> None:
    k = kontekst_testowy(conn)
    wynik = zapisz(
        k,
        ZapiszPodatekLokalny(
            podatek=PodatekLokalny.SRODKI_TRANSPORTOWE,
            rok=2025,
            dokument=DokumentLokalny.DEKLARACJA,
            gmina="Kraków",
            kwota=Decimal("1000.00"),
            raty=_cztery_raty(2025),
        ),
    )
    assert wynik.uwagi == ()
    assert [w.dokument for w in podatki_lokalne(k, PokazLokalne(2025)).wiersze] == [DokumentLokalny.DEKLARACJA]


def test_l20_nieistniejace_wpisy_i_rata(conn: sqlite3.Connection) -> None:
    k = kontekst_testowy(conn)
    wpis_id = _zapisz(k, rok=2025)
    with pytest.raises(Odmowa) as blad_popraw:
        popraw(k, PoprawPodatekLokalny(9999, DokumentLokalny.DECYZJA, "Łódź", Decimal("1000.00"), _cztery_raty(2025)))
    assert blad_popraw.value.kod == "rdzen.lokalnego_nie_ma"
    with pytest.raises(Odmowa) as blad_rata:
        zaplac_rate(k, ZaplacRateLokalna(wpis_id, 9, date(2025, 3, 1), Decimal("10.00")))
    assert blad_rata.value.kod == "rdzen.raty_nie_ma"
    with pytest.raises(Odmowa) as blad_gmina:
        zakoncz(k, ZakonczPodatekLokalny(PodatekLokalny.NIERUCHOMOSCI, "Gdańsk", date(2025, 12, 31)))
    assert (blad_gmina.value.kod, blad_gmina.value.pole) == ("rdzen.lokalnego_nie_ma", "gmina")


def test_l21_poprawa_dwoch_rat_na_jedna(conn: sqlite3.Connection) -> None:
    k = kontekst_testowy(conn)
    wpis_id = _zapisz(k, rok=2025)
    popraw(
        k,
        PoprawPodatekLokalny(
            wpis_id,
            DokumentLokalny.DECYZJA,
            "Łódź",
            Decimal("1000.00"),
            (RataPodatku(date(2025, 3, 15), Decimal("1000.00")),),
        ),
    )
    czynne = ordynacja_usluga.raty(k, NosicielRat.PODATEK_LOKALNY, wpis_id)
    assert [(r.nr, r.kwota) for r in czynne] == [(1, Decimal("1000.00"))]


def test_l22_koniec_w_jednej_gminie_nie_wycisza_drugiej(conn: sqlite3.Connection) -> None:
    k = kontekst_testowy(conn)
    _zapisz(k, rok=2026, gmina="Łódź")
    _zapisz(k, rok=2026, gmina="Kraków")
    zakoncz(k, ZakonczPodatekLokalny(PodatekLokalny.NIERUCHOMOSCI, "Łódź", date(2026, 12, 31)))
    assert [b.gmina for b in braki(k, 2027)] == ["Kraków"]


def test_l23_zobowiazania_za_marzec_zawieraja_rate_z_l07(conn: sqlite3.Connection) -> None:
    k = kontekst_testowy(conn)
    wpis_id = _zapisz(k, rok=2026, raty=(RataPodatku(date(2026, 3, 15), Decimal("1000.00")),))
    lista = rdzen_usluga.zobowiazania(k, Okres(date(2026, 3, 1), date(2026, 3, 31)))
    assert [z.encja_id for z in lista if z.encja == "podatek_lokalny"] == [f"{wpis_id}:1"]


def test_l24_pojazd_z_decyzja_ma_uwage_dt1(conn: sqlite3.Connection) -> None:
    k = kontekst_testowy(conn)
    wynik = zapisz(
        k,
        ZapiszPodatekLokalny(
            podatek=PodatekLokalny.SRODKI_TRANSPORTOWE,
            rok=2025,
            dokument=DokumentLokalny.DECYZJA,
            gmina="Kraków",
            kwota=Decimal("1000.00"),
            raty=_cztery_raty(2025),
        ),
    )
    assert wynik.uwagi == (UWAGA_DT1,)


def test_l25_zaplata_raty_przed_rokiem_podatku_przyjeta(conn: sqlite3.Connection) -> None:
    k = kontekst_testowy(conn)
    wpis_id = _zapisz(k, rok=2026)
    wplata_id = zaplac_rate(k, ZaplacRateLokalna(wpis_id, 1, date(2025, 12, 20), Decimal("250.00"))).id
    zobowiazanie = _zobowiazanie(k, wpis_id, 1, ROK_2026)
    assert (zobowiazanie.zostalo, zobowiazanie.zalatwiono) == (Decimal("0"), date(2025, 12, 20))
    assert wplata_id > 0


def test_zaplata_spozniona_rowna_kwocie_raty_zostawia_reszte(conn: sqlite3.Connection) -> None:
    # Rachunek ręczny, art. 55 § 2 OP i art. 56 § 1 OP:
    #   termin 16.03.2026, wpłata 250,00 zł dnia 16.07.2026 = 122 dni (17.03 do 16.07 włącznie);
    #   stopa 10,5 % od 5.03.2026 (rdzen.stawka_odsetek_zwloki);
    #   odsetki surowe = 250 x 0,105 x 122 / 365 = 8,774 zł, czyli powyżej progu 3 x 2,90 = 8,70 zł
    #   (art. 54 § 1 pkt 5), więc się naliczają; zaokrąglone do złotych = 9 zł;
    #   wpłata 250 dzieli się proporcjonalnie: na należność 250 x 250 / 259 = 241,31 zł, reszta 8,69 zł.
    # Zostaje należność 8,69 zł, więc zalatwiono jest puste.
    k = kontekst_testowy(conn)
    wpis_id = _zapisz(k, rok=2026)
    zaplac_rate(k, ZaplacRateLokalna(wpis_id, 1, date(2026, 7, 16), Decimal("250.00")))
    zobowiazanie = _zobowiazanie(k, wpis_id, 1, ROK_2026)
    assert (zobowiazanie.zostalo, zobowiazanie.zalatwiono) == (Decimal("8.69"), None)
