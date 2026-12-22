"""Testy `eliczydlo.terminarz`: Wielkanoc
liczona algorytmem Meeusa/Butchera, święta ustawowe, przesunięcie
terminu wypadającego w sobotę/niedzielę/święto na najbliższy dzień
roboczy, katalog terminów cyklicznych
i jednorazowych."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.podatki import rejestr_regul
from eliczydlo.terminarz import Termin, najblizsze, przesun_na_dzien_roboczy, roczne_kpir, swieta_ustawowe, wielkanoc
from eliczydlo.terminarz import model as terminarz_model


@pytest.mark.parametrize(
    "rok, oczekiwana",
    [
        (2024, date(2024, 3, 31)),
        (2025, date(2025, 4, 20)),
        (2026, date(2026, 4, 5)),
        (2027, date(2027, 3, 28)),
        (2028, date(2028, 4, 16)),
        (2029, date(2029, 4, 1)),
        (2030, date(2030, 4, 21)),
    ],
)
def test_wielkanoc_znane_daty(rok, oczekiwana):
    assert wielkanoc(rok) == oczekiwana


def test_swieta_ustawowe_zawiera_stale_daty_2027():
    swieta = swieta_ustawowe(2027)
    for oczekiwane in (
        date(2027, 1, 1),
        date(2027, 1, 6),
        date(2027, 5, 1),
        date(2027, 5, 3),
        date(2027, 8, 15),
        date(2027, 11, 1),
        date(2027, 11, 11),
        date(2027, 12, 25),
        date(2027, 12, 26),
    ):
        assert oczekiwane in swieta


def test_swieta_ustawowe_zawiera_ruchome_2026():
    # Wielkanoc 2026: 5.04 (niedziela) -> Poniedziałek Wielkanocny 6.04,
    # Zielone Świątki (+49 dni) 24.05, Boże Ciało (+60 dni) 4.06.
    swieta = swieta_ustawowe(2026)
    assert date(2026, 4, 5) in swieta
    assert date(2026, 4, 6) in swieta
    assert date(2026, 5, 24) in swieta
    assert date(2026, 6, 4) in swieta


def test_swieta_ustawowe_nie_zawiera_zwyklego_dnia_roboczego():
    assert date(2026, 8, 26) not in swieta_ustawowe(2026)


def test_swieta_ustawowe_wigilia_od_nowelizacji_2024():
    """24.12 (Wigilia) jest dniem ustawowo wolnym od ustawy z 6.12.2024 r.
    (Dz.U. 2024 poz. 1965, weszła w życie 1.02.2025) — pierwszy raz
    24.12.2025; rok 2024 i wcześniejsze mają ją jeszcze dniem roboczym.
    Bez niej bieg 7 dni roboczych z art. 106nf ust. 4 ustawy o VAT
    przechodzący przez Wigilię byłby o dzień za krótki."""
    assert date(2027, 12, 24) in swieta_ustawowe(2027)
    assert date(2026, 12, 24) in swieta_ustawowe(2026)
    assert date(2024, 12, 24) not in swieta_ustawowe(2024)


def test_przesun_na_dzien_roboczy_dzien_roboczy_bez_zmiany():
    dzien = date(2026, 8, 26)  # środa, brak święta
    assert przesun_na_dzien_roboczy(dzien) == dzien


def test_przesun_na_dzien_roboczy_niedziela_wrzesien_2026_obowiazkowy_przypadek():
    # Przypadek obowiązkowy: termin 20.09.2026 (niedziela)
    # wypada faktycznie 21.09.2026 (poniedziałek, nie jest świętem).
    assert przesun_na_dzien_roboczy(date(2026, 9, 20)) == date(2026, 9, 21)


def test_przesun_na_dzien_roboczy_sobota_przesuwa_przez_niedziele():
    # 19.09.2026 to sobota, 20.09.2026 niedziela, 21.09.2026 poniedziałek
    # (dzień roboczy, nie święto) -> przesunięcie o dwa dni.
    assert przesun_na_dzien_roboczy(date(2026, 9, 19)) == date(2026, 9, 21)


def test_przesun_na_dzien_roboczy_swieto_w_dzien_roboczy_ruchome():
    # Poniedziałek Wielkanocny 2026 jest dniem roboczego
    # tygodnia (poniedziałek), ale jest świętem ustawowym -> przesunięcie
    # na wtorek 7.04.2026 (nie jest świętem).
    assert przesun_na_dzien_roboczy(date(2026, 4, 6)) == date(2026, 4, 7)


def test_przesun_na_dzien_roboczy_lancuch_swiat_i_weekendu():
    # Boże Narodzenie 2026: 25.12 (piątek, święto), 26.12 (sobota,
    # ZARÓWNO święto jak i weekend), 27.12 (niedziela, weekend) ->
    # pierwszy dzień roboczy to poniedziałek 28.12.2026.
    assert przesun_na_dzien_roboczy(date(2026, 12, 25)) == date(2026, 12, 28)


def test_przesun_na_dzien_roboczy_rok_2027():
    # Boże Narodzenie 2027 wypada w sobotę (25.12.2027) -> 26.12 (święto
    # i niedziela) -> pierwszy dzień roboczy: poniedziałek 27.12.2027.
    assert przesun_na_dzien_roboczy(date(2027, 12, 25)) == date(2027, 12, 27)


def test_najblizsze_od_niedzieli_20_09_2026_zwraca_przesuniety_termin():
    terminy = najblizsze(date(2026, 9, 20))
    termin_20 = next(t for t in terminy if t.data_ustawowa == date(2026, 9, 20))
    assert termin_20.data == date(2026, 9, 21)
    assert isinstance(termin_20, Termin)


def test_najblizsze_sortuje_jednorazowe_i_cykliczne_po_dacie_efektywnej():
    """Od 26.08.2026 wystapienia cykliczne to DRA i zaliczka PIT 20.09 (niedziela, przesunięte na 21.09)
    oraz JPK_V7 25.09 (piątek). Jednorazowy termin 1.09.2026 (wtorek) wypada przed nimi, więc idzie na początek.
    Lista z zachowaną kolejnością reguł (bez sortowania) kończyłaby się na jednorazowym."""
    jednorazowy = (date(2026, 9, 1), "Termin jednorazowy testowy")
    terminy = najblizsze(date(2026, 8, 26), terminy_jednorazowe=[jednorazowy])
    assert [(t.data, t.opis) for t in terminy] == [
        (date(2026, 9, 1), "Termin jednorazowy testowy"),
        (date(2026, 9, 21), terminarz_model.REGULA_DRA[1]),
        (date(2026, 9, 21), terminarz_model.REGULA_ZALICZKA_PIT[1]),
        (date(2026, 9, 25), terminarz_model.REGULA_JPK_VAT[1]),
    ]


def _jpk_roczne(od: date, jpk_za_rok: int | None) -> list:
    przesuwane, nieprzesuwane = roczne_kpir(od, jpk_za_rok=jpk_za_rok, forma_zeznania=None)
    return najblizsze(
        od,
        reguly_cykliczne=(),
        terminy_jednorazowe=przesuwane,
        terminy_jednorazowe_nieprzesuwane=nieprzesuwane,
    )


def test_jpk_kpir_za_2026_ma_termin_30_04_2027_piatek_bez_przesuniecia():
    terminy = _jpk_roczne(date(2027, 4, 1), jpk_za_rok=2026)
    termin_jpk = next(t for t in terminy if "JPK_PKPiR" in t.opis)
    assert termin_jpk.data == date(2027, 4, 30)
    assert termin_jpk.data_ustawowa == date(2027, 4, 30)


def test_jpk_kpir_po_terminie_znika_z_listy():
    # 1.05.2027 > 30.04.2027: termin za 2026 nie jest już najbliższy.
    terminy = _jpk_roczne(date(2027, 5, 1), jpk_za_rok=2026)
    assert not any("JPK_PKPiR" in t.opis for t in terminy)


def test_jpk_kpir_za_2027_przesuwa_niedziele_30_04_2028_przez_swieto():
    # 30.04.2028 to niedziela; 1.05.2028 to Święto Pracy (poniedziałek),
    # więc pierwszy dzień roboczy to 2.05.2028.
    terminy = _jpk_roczne(date(2028, 1, 10), jpk_za_rok=2027)
    termin_jpk = next(t for t in terminy if "JPK_PKPiR" in t.opis)
    assert termin_jpk.data_ustawowa == date(2028, 4, 30)
    assert termin_jpk.data == date(2028, 5, 2)


def test_wniosek_rzs_r_za_2026_zostaje_na_liscie_po_terminie_dra():
    """Wniosek za 2026 wypada 31.05.2027 (30.05 to niedziela). Rok wniosku liczy się z jego własnego terminu,
    więc 25.05.2027, już po DRA za 2026 r. (20.05), wniosek jest na liście. Ręcznie: 31.05.2027 to poniedziałek."""
    przesuwane, _ = roczne_kpir(date(2027, 5, 25), jpk_za_rok=None, forma_zeznania=None)

    wnioski = [(d, opis) for d, opis in przesuwane if opis.startswith("Wniosek o zwrot")]
    assert [d for d, _ in wnioski] == [date(2027, 5, 31)]
    assert "za 2026 r." in wnioski[0][1]


def test_wniosek_rzs_r_za_2027_nie_wypada_w_terminarzu():
    """Wniosek za 2027 r. wypadłby 2.06.2028, po 16.09.2027, więc zwrot idzie z urzędu i terminarz go nie pokazuje.
    Ręcznie: 30.04.2028 to niedziela, 1.05 święto, zeznanie wypada 2.05.2028; miesiąc później to 2.06.2028 (piątek)."""
    przesuwane, _ = roczne_kpir(date(2028, 1, 3), jpk_za_rok=None, forma_zeznania=None)

    assert not [opis for _, opis in przesuwane if opis.startswith("Wniosek o zwrot")]
    assert terminarz_model.wniosek_o_zwrot_skladki_obowiazuje(2026) is True
    assert terminarz_model.wniosek_o_zwrot_skladki_obowiazuje(2027) is False


def test_roczne_kpir_bez_roku_jpk_nie_dodaje_terminu_jpk():
    przesuwane, _ = roczne_kpir(date(2027, 4, 1), jpk_za_rok=None, forma_zeznania=None)
    assert not any("JPK_PKPiR" in opis for _, opis in przesuwane)


def test_jpk_kpir_bez_jpk_st_nazywa_tylko_pkpir():
    # Zwolnienie z DU/2026/1695 § 1 pkt 2 znosi JPK_ST za 2026 r., termin 30.04.2027 zostaje.
    przesuwane, _ = roczne_kpir(date(2027, 4, 1), jpk_za_rok=2026, forma_zeznania=None, jpk_st=False)
    jpk = [(data, opis) for data, opis in przesuwane if "JPK_PKPiR" in opis]
    assert jpk == [(date(2027, 4, 30), "JPK_PKPiR (ryczałt: JPK_EWP) za 2026 r.: wysyłka do urzędu skarbowego")]


def test_najblizsze_grudzien_2027_przesuwa_termin_25_dnia_przez_swieta():
    # Grudniowy termin 25. dnia miesiąca to dosłownie Boże Narodzenie —
    # musi się przesunąć na pierwszy dzień roboczy po świętach.
    terminy = najblizsze(date(2027, 12, 15))
    termin_25 = next(t for t in terminy if t.data_ustawowa == date(2027, 12, 25))
    assert termin_25.data == date(2027, 12, 27)


# --- DRA i RCA płatnika z osobowością prawną (art. 47 ust. 1 pkt 3) ---------


def test_regula_dra_osoby_prawnej_ma_dzien_15_i_opis_o_dra():
    # art. 47 ust. 1 pkt 3 ustawy o systemie ubezpieczeń społecznych
    # (t.j. Dz.U. 2026 poz. 1474, sprawdzone w ELI; wcześniejszy tekst
    # jednolity poz. 199 wygasł 8.11.2026), dosłownie: „do 15 dnia
    # następnego miesiąca – dla płatników składek posiadających osobowość
    # prawną”. Pkt 4 — „do 20 dnia następnego miesiąca – dla pozostałych
    # płatników składek” — to `REGULA_DRA` na dzień 20.
    klucz, opis = terminarz_model.REGULA_DRA_OSOBY_PRAWNEJ
    assert klucz == rejestr_regul.DRA_DZIEN_OSOBY_PRAWNEJ
    assert terminarz_model.dzien_terminu(terminarz_model.REGULA_DRA_OSOBY_PRAWNEJ, date(2026, 11, 1)) == 15
    assert "DRA" in opis


def test_wystapienia_dra_osoby_prawnej_grudzien_2026_i_styczen_2027():
    # Termin za 2026-11: 15.12.2026 — grudzień 2026 zaczyna się we wtorek,
    # więc 15.12 to wtorek, dzień roboczy, bez przesunięcia. Termin za
    # 2026-12: 15.01.2027 — styczeń 2027 zaczyna się w piątek, więc 15.01
    # to piątek, także bez przesunięcia.
    slownik = dict(
        terminarz_model.wystapienia(
            date(2026, 11, 1),
            date(2027, 1, 15),
            terminarz_model.REGULA_DRA_OSOBY_PRAWNEJ,
        )
    )
    assert slownik["2026-11"].data == date(2026, 12, 15)
    assert slownik["2026-11"].data_ustawowa == date(2026, 12, 15)
    assert slownik["2026-12"].data == date(2027, 1, 15)
    assert slownik["2026-12"].data_ustawowa == date(2027, 1, 15)


def test_wystapienia_dra_osoby_prawnej_niedziela_przesuwa_na_poniedzialek():
    # 15.11.2026 wypada w niedzielę (listopad 2026 zaczyna się w niedzielę).
    # Art. 12 § 5 Ordynacji podatkowej, stosowany do składek przez art. 31
    # i art. 32 ust. 1 u.s.u.s., przesuwa termin na poniedziałek 16.11.2026.
    wystapienia = terminarz_model.wystapienia(
        date(2026, 10, 1),
        date(2026, 11, 16),
        terminarz_model.REGULA_DRA_OSOBY_PRAWNEJ,
    )
    okres, termin = wystapienia[-1]
    assert okres == "2026-10"
    assert termin.data == date(2026, 11, 16)
    assert termin.data_ustawowa == date(2026, 11, 15)


def test_najblizsze_dra_osoby_prawnej_od_siodmego_grudnia_2026():
    # Od 2026-12-07 najbliższy termin reguły 15-dniowej to 15.12.2026 — DRA
    # za listopad; termin za grudzień (15.01.2027) jest dopiero następny.
    terminy = najblizsze(
        date(2026, 12, 7),
        reguly_cykliczne=(terminarz_model.REGULA_DRA_OSOBY_PRAWNEJ,),
        terminy_jednorazowe=(),
    )
    assert [(t.data, t.data_ustawowa) for t in terminy] == [
        (date(2026, 12, 15), date(2026, 12, 15))
    ]


def test_podmiana_reguly_w_rejestrze_zmienia_termin(monkeypatch):
    # DRA za styczeń 2027 (JDG) przypada na 20. dzień lutego, czyli 20.02.2027 (sobota, przesunięcie
    # na poniedziałek). Nowa wartość od 1.01.2027 w rejestrze to 25. dzień: termin ustawowy staje się
    # 25.02.2027, a za grudzień 2026 zostaje dawny dzień 20. Dzień czytany jest z okresu, nie ze stałej.
    okres_styczen = (date(2027, 1, 1), date(2027, 2, 28), terminarz_model.REGULA_DRA)
    assert terminarz_model.wystapienia(*okres_styczen)[0][1].data_ustawowa == date(2027, 2, 20)

    nowa = rejestr_regul.Regula(
        klucz=rejestr_regul.DRA_DZIEN_POZOSTALI,
        wartosc=Decimal("25"),
        obowiazuje_od=date(2027, 1, 1),
        obowiazuje_do=None,
        zrodlo="test podmiany dnia terminu w rejestrze",
        podstawy=(rejestr_regul.Podstawa("DU/1998/887", "art. 47 ust. 1 pkt 4"),),
        zakres=rejestr_regul.ZAKRES_TERMINY,
    )
    monkeypatch.setattr(rejestr_regul, "REGULY", (*rejestr_regul.REGULY, nowa))

    styczen = terminarz_model.wystapienia(*okres_styczen)
    assert [(okres, t.data_ustawowa) for okres, t in styczen] == [("2027-01", date(2027, 2, 25))]
    grudzien = terminarz_model.wystapienia(date(2026, 12, 1), date(2027, 1, 31), terminarz_model.REGULA_DRA)
    assert [(okres, t.data_ustawowa) for okres, t in grudzien] == [("2026-12", date(2027, 1, 20))]
