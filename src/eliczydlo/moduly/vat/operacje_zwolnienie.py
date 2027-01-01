"""Operacje zwolnienia z VAT: zapis wyłączenia ze zwolnienia i przyczyny utraty.

Żadnych reguł ani SQL, tylko deklaracja.
"""

from __future__ import annotations

from typing import Never

from eliczydlo.moduly.vat import usluga_zwolnienie
from eliczydlo.moduly.vat.dane import Przyczyna, Wylaczenie, Zapisane, ZapiszPrzyczyne, ZapiszWylaczenie
from eliczydlo.operacje.deklaracja import Nazwy, Operacja, PoleWejscia, Skutek, WynikKarta

# Nazwy są takie same jak w tabeli `vat.wylaczenia_zwolnienia`, a test pilnuje tej zgodności.
_NAZWY_WYLACZENIA: Nazwy = (
    (Wylaczenie.ZAL_12, "Metale szlachetne i inne towary z załącznika nr 12"),
    (
        Wylaczenie.AKCYZA,
        "Towary akcyzowe, oprócz energii elektrycznej, wyrobów tytoniowych i samochodów osobowych będących "
        "środkami trwałymi",
    ),
    (Wylaczenie.BUDYNKI, "Budynki i budowle w przypadkach z art. 43 ust. 1 pkt 10 lit. a i b"),
    (Wylaczenie.TERENY_BUDOWLANE, "Tereny budowlane"),
    (Wylaczenie.NOWE_SRODKI_TRANSPORTU, "Nowe środki transportu"),
    (Wylaczenie.ODLEGLOSC_20_42, "Kosmetyki sprzedawane na odległość"),
    (Wylaczenie.ODLEGLOSC_26, "Komputery, wyroby elektroniczne i optyczne sprzedawane na odległość"),
    (Wylaczenie.ODLEGLOSC_27, "Urządzenia elektryczne sprzedawane na odległość"),
    (Wylaczenie.ODLEGLOSC_28, "Maszyny i urządzenia sprzedawane na odległość"),
    (Wylaczenie.CZESCI_45, "Części i akcesoria do samochodów i motocykli, przy każdej sprzedaży"),
    (Wylaczenie.PRAWNICZE, "Usługi prawnicze"),
    (Wylaczenie.DORADZTWO, "Usługi doradztwa, oprócz rolniczego"),
    (Wylaczenie.JUBILERSKIE, "Usługi jubilerskie"),
    (Wylaczenie.SCIAGANIE_DLUGOW, "Ściąganie długów, w tym factoring"),
)
_NAZWY_PRZYCZYNY: Nazwy = (
    (Przyczyna.LIMIT, "Przekroczony limit sprzedaży"),
    (Przyczyna.REZYGNACJA, "Rezygnacja ze zwolnienia"),
    (Przyczyna.WYLACZENIE, "Wyłączenie towaru albo usługi ze zwolnienia"),
)
_ZAPISANO_WYLACZENIE = "Zapisano wyłączenie ze zwolnienia."
_ZAPISANO_PRZYCZYNE = "Zapisano przyczynę utraty zwolnienia."
_COFNIECIE = "Odpowiedź cofniesz przyciskiem „Cofnij wpis”."

# Bez jawnego typu mypy nie wnioskuje typu operacji, której R i P zostają Never.
type OperacjaZwolnienie = (
    Operacja[ZapiszWylaczenie, Zapisane, Never, Never] | Operacja[ZapiszPrzyczyne, Zapisane, Never, Never]
)

OPERACJE: tuple[OperacjaZwolnienie, ...] = (
    Operacja(
        klucz="vat.wylaczenia_zapisz",
        nazwa="Zapisz wyłączenie ze zwolnienia",
        opis="Towar albo usługa wyłączona ze zwolnienia z VAT i dzień początku. Bez kodu: brak wyłączeń",
        skutek=Skutek.ZAPIS,
        polecenie=ZapiszWylaczenie,
        wykonaj=usluga_zwolnienie.zapisz_wylaczenie,
        pola=(
            PoleWejscia(
                nazwa="kod",
                etykieta="Towar albo usługa wyłączona",
                nazwy=_NAZWY_WYLACZENIA,
                nieobowiazkowe=True,
                podpowiedz="Puste znaczy, że w tym roku nie ma takiej sprzedaży",
            ),
            PoleWejscia(nazwa="od", etykieta="Pierwsza taka sprzedaż"),
            PoleWejscia(
                nazwa="do",
                etykieta="Ostatnia taka sprzedaż",
                nieobowiazkowe=True,
                podpowiedz="Puste znaczy koniec roku pierwszej sprzedaży",
            ),
        ),
        wynik=WynikKarta(zdanie=lambda _wynik: _ZAPISANO_WYLACZENIE),
        cofniecie=_COFNIECIE,
    ),
    Operacja(
        klucz="vat.przyczyna_utraty_zapisz",
        nazwa="Zapisz przyczynę utraty zwolnienia",
        opis="Dzień utraty zwolnienia z VAT i powód, którym program ocenia powrót do zwolnienia",
        skutek=Skutek.ZAPIS,
        polecenie=ZapiszPrzyczyne,
        wykonaj=usluga_zwolnienie.zapisz_przyczyne,
        pola=(
            PoleWejscia(nazwa="dzien", etykieta="Dzień utraty zwolnienia"),
            PoleWejscia(nazwa="przyczyna", etykieta="Powód utraty", nazwy=_NAZWY_PRZYCZYNY),
        ),
        wynik=WynikKarta(zdanie=lambda _wynik: _ZAPISANO_PRZYCZYNE),
        cofniecie=_COFNIECIE,
    ),
)
