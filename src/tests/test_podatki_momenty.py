"""Momenty podatkowe PIT i VAT.

Testy są na samych datach, bez bazy i bez faktury — reguła prawna albo
jest odwzorowana poprawnie, albo nie, i nie potrzeba do tego stawiania
całej ścieżki wystawiania.

Przypadek przewodni pochodzi wprost z założeń: usługa wykonana 28.09,
zafakturowana 20.10 — październik w JPK_V7M, wrzesień w przychodzie
PIT."""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from eliczydlo.podatki.momenty import (
    data_obowiazku_vat,
    data_przychodu_pit,
    dzien_przychodu_faktury,
    dzien_w_polsce,
    obowiazek_wdt,
    okres_miesieczny,
    termin_wystawienia_faktury,
)

#: Termin faktury za usługę budowlaną: 30 dni od wykonania usługi (art. 106i ust. 3 pkt 1 ustawy o VAT).
TERMIN_FAKTURY_BUDOWLANEJ = timedelta(days=30)


@pytest.mark.parametrize(
    ("dostawa", "wystawienie", "oczekiwany"),
    [
        # Wystawienie przed 15. dniem następnego miesiąca: obowiązek z wystawienia.
        (date(2026, 10, 29), date(2026, 11, 4), date(2026, 11, 4)),
        # Wystawienie po 15.: obowiązek ogranicza termin 15. dnia następnego miesiąca. 15.11.2026
        # to niedziela, więc termin przechodzi na poniedziałek 16.11 (art. 12 § 5 Ordynacji podatkowej).
        (date(2026, 10, 29), date(2026, 11, 20), date(2026, 11, 16)),
        # Przełom roku: dostawa w grudniu, termin 15 stycznia następnego roku.
        (date(2026, 12, 20), date(2027, 1, 20), date(2027, 1, 15)),
        # Dostawa w grudniu, wystawienie w styczniu przed 15.: obowiązek z wystawienia.
        (date(2026, 12, 20), date(2027, 1, 5), date(2027, 1, 5)),
    ],
)
def test_obowiazek_wdt_min_z_wystawienia_i_15_dnia_nastepnego_miesiaca(dostawa, wystawienie, oczekiwany):
    # art. 20 ust. 1 ustawy o VAT. Pokrywa datę granicy i przełom roku, bo tu
    # łatwo o pomyłkę z miesiącem (dawny błąd: obowiązek liczony od dostawy).
    assert obowiazek_wdt(dostawa, wystawienie) == oczekiwany


@pytest.mark.parametrize(
    ("chwila", "dzien"),
    [
        # Faktura Dostawca 100200, przyjęcie w KSeF (produkcja).
        ("2026-11-04T06:57:34.088427+00:00", date(2026, 11, 4)),
        # Zima UTC+1: 22:59 UTC to jeszcze ten dzień, 23:00 UTC już następny.
        ("2026-11-30T22:59:59+00:00", date(2026, 11, 30)),
        ("2026-11-30T23:00:00+00:00", date(2026, 12, 1)),
        # Lato UTC+2: 22:00 UTC to już następny dzień.
        ("2026-08-31T21:59:59+00:00", date(2026, 8, 31)),
        ("2026-08-31T22:00:00+00:00", date(2026, 9, 1)),
        # 2026: czas letni od niedzieli 29.03 01:00 UTC do niedzieli 25.10 01:00 UTC.
        ("2026-03-28T22:30:00+00:00", date(2026, 3, 28)),
        ("2026-03-29T22:30:00+00:00", date(2026, 3, 30)),
        ("2026-10-24T22:30:00+00:00", date(2026, 10, 25)),
        ("2026-10-25T22:30:00+00:00", date(2026, 10, 25)),
        # Chwila w innej strefie liczy się przez UTC.
        ("2026-11-30T19:30:00-04:00", date(2026, 12, 1)),
        # Sam dzień (faktura spoza KSeF) wraca bez zmian.
        ("2026-09-10", date(2026, 9, 10)),
    ],
)
def test_dzien_w_polsce_z_chwili_ksef(chwila, dzien):
    assert dzien_w_polsce(chwila) == dzien


def test_dzien_w_polsce_odmawia_chwili_bez_strefy():
    with pytest.raises(ValueError, match="bez strefy"):
        dzien_w_polsce("2026-11-30T23:30:00")


def test_przelom_miesiaca_rozdziela_pit_i_vat():
    """Przypadek z założeń. Jedna faktura, dwa różne miesiące w dwóch
    różnych rozliczeniach — i to jest poprawne, nie błąd."""
    wykonanie = date(2026, 9, 28)
    wystawienie = date(2026, 10, 20)

    pit = data_przychodu_pit(wykonanie, wystawienie)
    vat = data_obowiazku_vat(wykonanie, wystawienie, usluga_budowlana=True, nabywca_rodzaj_id="nip")

    assert okres_miesieczny(pit) == "2026-09"
    assert okres_miesieczny(vat) == "2026-10"


def test_typowa_faktura_tego_samego_dnia_daje_ten_sam_miesiac():
    """Zdecydowana większość faktur ma obie daty tego samego dnia —
    nowa reguła nie może ich ruszyć."""
    dzien = date(2026, 8, 25)
    assert data_przychodu_pit(dzien, dzien) == dzien
    assert data_obowiazku_vat(dzien, dzien, usluga_budowlana=True, nabywca_rodzaj_id="nip") == dzien
    assert data_obowiazku_vat(dzien, dzien, usluga_budowlana=False, nabywca_rodzaj_id="nip") == dzien


def test_pit_bierze_najwczesniejsza_z_trzech_dat():
    wykonanie = date(2026, 9, 28)
    wystawienie = date(2026, 10, 20)
    zaplata = date(2026, 9, 10)

    assert data_przychodu_pit(wykonanie, wystawienie, zaplata) == zaplata
    assert data_przychodu_pit(wykonanie, wystawienie) == wykonanie


def test_faktura_wystawiona_przed_wykonaniem_przesuwa_przychod_wczesniej():
    """Fakturę wolno wystawić przed wykonaniem usługi — wtedy to ona
    wyznacza przychód w PIT (art. 14 ust. 1c: „nie później niż”)."""
    wykonanie = date(2026, 10, 5)
    wystawienie = date(2026, 9, 30)
    assert data_przychodu_pit(wykonanie, wystawienie) == wystawienie


def test_usluga_niebudowlana_idzie_wedlug_wykonania():
    """Zasada ogólna, art. 19a ust. 1 — data wystawienia nie ma tu nic
    do rzeczy."""
    wykonanie = date(2026, 9, 28)
    wystawienie = date(2026, 10, 20)
    assert data_obowiazku_vat(
        wykonanie, wystawienie, usluga_budowlana=False, nabywca_rodzaj_id="nip"
    ) == wykonanie


def test_spoznione_fakturowanie_nie_przesuwa_vat_w_nieskonczonosc():
    """Art. 19a ust. 7: obowiązek powstaje najpóźniej z upływem terminu
    na wystawienie faktury, czyli 30. dnia od wykonania usługi.

    Bez tej reguły wystarczyłoby nie wystawiać faktury, żeby nie płacić
    VAT-u — dlatego jej brak byłby błędem na korzyść podatnika, czyli
    tym rodzajem, który wychodzi dopiero przy kontroli."""
    wykonanie = date(2026, 9, 1)
    wystawienie_po_terminie = date(2026, 12, 15)

    wynik = data_obowiazku_vat(
        wykonanie, wystawienie_po_terminie, usluga_budowlana=True, nabywca_rodzaj_id="nip"
    )
    assert wynik == wykonanie + TERMIN_FAKTURY_BUDOWLANEJ
    assert wynik == date(2026, 10, 1)
    assert okres_miesieczny(wynik) == "2026-10"


def test_faktura_w_ostatnim_dniu_terminu_liczy_sie_normalnie():
    """Granica: 30. dzień jeszcze mieści się w terminie, więc decyduje
    data wystawienia, a nie reguła awaryjna. Off-by-one w tym miejscu
    przesuwa cały okres deklaracji."""
    wykonanie = date(2026, 9, 1)
    ostatni_dzien = wykonanie + TERMIN_FAKTURY_BUDOWLANEJ

    assert data_obowiazku_vat(
        wykonanie, ostatni_dzien, usluga_budowlana=True, nabywca_rodzaj_id="nip"
    ) == ostatni_dzien


def test_zaliczka_przed_wykonaniem_wyprzedza_obie_reguly():
    """Art. 19a ust. 8 — otrzymanie zapłaty przed wykonaniem usługi
    rodzi obowiązek w chwili jej otrzymania."""
    wykonanie = date(2026, 10, 5)
    wystawienie = date(2026, 10, 6)
    zaliczka = date(2026, 9, 20)

    assert data_obowiazku_vat(
        wykonanie, wystawienie, usluga_budowlana=True, nabywca_rodzaj_id="nip", data_zaplaty=zaliczka
    ) == zaliczka


def test_zaplata_po_wykonaniu_nie_zmienia_niczego():
    """Zapłata PO wykonaniu nie cofa ani nie przesuwa obowiązku —
    liczy się wtedy zwykła reguła."""
    wykonanie = date(2026, 9, 28)
    wystawienie = date(2026, 10, 20)
    zaplata = date(2026, 11, 15)

    assert data_obowiazku_vat(
        wykonanie, wystawienie, usluga_budowlana=True, nabywca_rodzaj_id="nip", data_zaplaty=zaplata
    ) == wystawienie


def test_termin_faktury_przechodzi_na_dzien_roboczy_z_dnia_wolnego():
    # Ręcznie: 15.11.2026 to niedziela, więc termin z art. 106i ust. 1 to poniedziałek 16.11.2026.
    assert termin_wystawienia_faktury(date(2026, 10, 20), usluga_budowlana=False, nabywca_rodzaj_id="nip") == date(2026, 11, 16)
    # Ręcznie: 15.10.2026 to czwartek, bez przesunięcia.
    assert termin_wystawienia_faktury(date(2026, 9, 1), usluga_budowlana=False, nabywca_rodzaj_id="nip") == date(2026, 10, 15)
    # Ręcznie: 10.09 + 30 dni = sobota 10.10.2026, termin przechodzi na poniedziałek 12.10.2026.
    assert termin_wystawienia_faktury(date(2026, 9, 10), usluga_budowlana=True, nabywca_rodzaj_id="nip") == date(2026, 10, 12)


def test_obowiazek_vat_budowlany_z_soboty_terminu_przechodzi_na_poniedzialek():
    # Ręcznie: wykonanie 10.09.2026 + 30 dni = sobota 10.10.2026, termin 12.10.2026 (poniedziałek).
    # Faktura spóźniona (15.12.2026), więc obowiązek wychodzi z terminu, nie z wystawienia.
    wynik = data_obowiazku_vat(date(2026, 9, 10), date(2026, 12, 15), usluga_budowlana=True, nabywca_rodzaj_id="nip")
    assert wynik == date(2026, 10, 12)
    assert okres_miesieczny(wynik) == "2026-10"


# C075#3: usługa z art. 19a ust. 5 pkt 4 (najem). Obowiązek z wystawienia faktury, a przy spóźnieniu
# z upływem terminu płatności (ust. 7); zaliczka go nie rodzi (ust. 8 pkt 2).


def test_najem_wystawiony_przed_sprzedaza_daje_obowiazek_z_wystawienia():
    """Najem: sprzedaż 31.10.2026, wystawiona 28.09.2026, termin płatności 30.10.2026. Obowiązek
    wypada z wystawieniem, czyli 28.09 (wrzesień), a nie z datą sprzedaży 31.10. Bez poprawki
    funkcja nie zna argumentu i wynik to 31.10."""
    wynik = data_obowiazku_vat(
        date(2026, 10, 31),
        date(2026, 9, 28),
        usluga_budowlana=False,
        nabywca_rodzaj_id="nip",
        usluga_art19a_5pkt4=True,
        termin_platnosci=date(2026, 10, 30),
    )
    assert wynik == date(2026, 9, 28)


def test_najem_spozniony_daje_obowiazek_z_terminem_platnosci():
    """Najem wystawiony 05.11.2026 po terminie płatności 30.10.2026: ust. 7 przesuwa obowiązek
    na 30.10 (październik), a nie na 05.11."""
    wynik = data_obowiazku_vat(
        date(2026, 10, 31),
        date(2026, 11, 5),
        usluga_budowlana=False,
        nabywca_rodzaj_id="nip",
        usluga_art19a_5pkt4=True,
        termin_platnosci=date(2026, 10, 30),
    )
    assert wynik == date(2026, 10, 30)


def test_zaliczka_nie_rodzi_obowiazku_dla_najmu():
    """Zapłata 01.09.2026 przed wykonaniem 31.10.2026 nie wyznacza obowiązku przy usłudze z pkt 4
    (ust. 8 pkt 2). Obowiązek zostaje z wystawienia 28.09, a nie z zaliczki 01.09."""
    wynik = data_obowiazku_vat(
        date(2026, 10, 31),
        date(2026, 9, 28),
        usluga_budowlana=False,
        nabywca_rodzaj_id="nip",
        data_zaplaty=date(2026, 9, 1),
        usluga_art19a_5pkt4=True,
        termin_platnosci=date(2026, 10, 30),
    )
    assert wynik == date(2026, 9, 28)


def test_najem_bez_terminu_platnosci_jest_odmowa():
    """Bez terminu płatności nie ma daty z ust. 7, więc funkcja odmawia zamiast zgadywać."""
    with pytest.raises(ValueError):
        data_obowiazku_vat(
            date(2026, 10, 31),
            date(2026, 9, 28),
            usluga_budowlana=False,
            nabywca_rodzaj_id="nip",
            usluga_art19a_5pkt4=True,
        )


# C075#4: usługa okresowa (art. 14 ust. 1e PIT). Przychód na ostatni dzień okresu, czyli data sprzedaży.


def test_czynsz_okresowy_wystawiony_wczesniej_jest_przychodem_w_koncu_okresu():
    """Czynsz za październik: faktura 28.09.2026, data sprzedaży 31.10.2026 (koniec okresu). Przychód
    to 31.10 (październik), a nie 28.09 (wrzesień). Bez poprawki wynik to 28.09."""
    wynik = data_przychodu_pit(date(2026, 10, 31), date(2026, 9, 28), okresowa=True)
    assert wynik == date(2026, 10, 31)
    assert okres_miesieczny(wynik) == "2026-10"


def test_okresowa_bez_daty_sprzedazy_nie_zgaduje_dnia():
    """Bez daty sprzedaży nie ma końca okresu; funkcja odmawia zamiast brać datę wystawienia."""
    with pytest.raises(ValueError):
        dzien_przychodu_faktury(None, date(2026, 9, 28), okresowa=True)


# Art. 19a ust. 5 pkt 3 lit. a w zw. z art. 106b ust. 1 pkt 1: reguła budowlana dotyczy usługi na rzecz podatnika
# albo osoby prawnej. Konsument (`brak_id`) wpada w zasadę ogólną z art. 19a ust. 1.


def test_budowlana_dla_nabywcy_spoza_ue_liczy_sie_z_wystawienia():
    """Firma z Wielkiej Brytanii (`nr_id`) jest podatnikiem, więc usługa budowlana idzie z wystawieniem.
    Ręcznie: wykonanie 28.11.2026, faktura 10.12.2026, termin 28.11 + 30 dni = 28.12, więc obowiązek 10.12.
    Bez poprawki rodzaj `nr_id` wyłączał regułę i wynik to 28.11 (listopad)."""
    wynik = data_obowiazku_vat(
        date(2026, 11, 28), date(2026, 12, 10), usluga_budowlana=True, nabywca_rodzaj_id="nr_id"
    )
    assert wynik == date(2026, 12, 10)
    assert okres_miesieczny(wynik) == "2026-12"


def test_budowlana_dla_konsumenta_idzie_wedlug_wykonania():
    """Remont dla osoby prywatnej (`brak_id`) wykonany 28.12.2026, faktura 5.01.2027. Konsument nie jest
    podatnikiem z art. 106b ust. 1 pkt 1, więc obowiązek z wykonania: grudzień 2026, nie styczeń 2027.
    Bez poprawki reguła budowlana dawała 5.01.2027."""
    wynik = data_obowiazku_vat(
        date(2026, 12, 28), date(2027, 1, 5), usluga_budowlana=True, nabywca_rodzaj_id="brak_id"
    )
    assert wynik == date(2026, 12, 28)
    assert okres_miesieczny(wynik) == "2026-12"


def test_termin_faktury_budowlanej_zalezy_od_nabywcy():
    """Art. 106i ust. 3 pkt 1 idzie tylko za usługą z art. 19a ust. 5 pkt 3 lit. a. Dla konsumenta termin to
    15. dzień następnego miesiąca. Ręcznie: wykonanie 28.12.2026, termin dla konsumenta 15.01.2027 (piątek).
    Dla `nr_id` ten sam dzień to 28.12 + 30 dni = 27.01.2027 (środa)."""
    assert termin_wystawienia_faktury(
        date(2026, 12, 28), usluga_budowlana=True, nabywca_rodzaj_id="brak_id"
    ) == date(2027, 1, 15)
    assert termin_wystawienia_faktury(
        date(2026, 12, 28), usluga_budowlana=True, nabywca_rodzaj_id="nr_id"
    ) == date(2027, 1, 27)
