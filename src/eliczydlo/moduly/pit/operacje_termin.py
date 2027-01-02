"""Operacje zeznania rocznego PIT: termin i urząd z odczytu oraz zapis wyjazdu za granicę."""

from __future__ import annotations

from datetime import date
from typing import Never

from eliczydlo.moduly.pit import usluga_zeznanie_termin
from eliczydlo.moduly.pit.dane_termin import (
    PokazTerminZeznania,
    Rezydencja,
    WynikTerminuZeznania,
    WynikWyjazdu,
    WyjazdPodatnika,
    ZapiszWyjazd,
)
from eliczydlo.operacje.deklaracja import KolumnaWyniku, Operacja, PoleWejscia, Skutek, WynikKarta
from eliczydlo.silnik.firma import Opodatkowanie
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Gdy

_GDY_WSPOLNIK = Gdy(opodatkowanie=(Opodatkowanie.U_WSPOLNIKOW,))


def _dzien_terminu(rok: int) -> date:
    # Termin liczy się na 30 kwietnia roku następnego, a zbyt duży rok nie może tu wywalić programu.
    return date(min(max(rok, 1), 9998) + 1, 4, 30)


def _dzien_pokazu(p: PokazTerminZeznania) -> date:
    return _dzien_terminu(p.rok)


def _dzien_zapisu(p: ZapiszWyjazd) -> date:
    return _dzien_terminu(p.rok)


def _pokaz(k: Kontekst, p: PokazTerminZeznania) -> WynikTerminuZeznania:
    obliczenie = usluga_zeznanie_termin.termin(k, p.rok, p.wspolnik_id, p.zlozono, p.rezydencja)
    # Bez złożenia urząd pokazuje się na dziś, bo to dzień, w którym zeznanie mogłoby trafić do urzędu.
    dzien_urzedu = k.zegar.dzis() if p.zlozono is None else p.zlozono
    urzad = usluga_zeznanie_termin.urzad(
        k, p.rok, p.wspolnik_id, dzien_urzedu, p.rezydencja, p.urzad_zagraniczny
    )
    ostatni = _data(obliczenie, "ostatni_dzien")
    if p.zlozono is None:
        return WynikTerminuZeznania(
            zdanie=f"Zeznanie trzeba złożyć do {ostatni:%d.%m.%Y}.",
            ostatni_dzien=f"{ostatni:%d.%m.%Y}",
            uznane="jeszcze nie złożono",
            urzad=urzad,
        )
    uznane = _data(obliczenie, "uznane_za_zlozone")
    w_terminie = obliczenie.ustalenie("w_terminie").wartosc
    zdanie = "Zeznanie złożone w terminie." if w_terminie is True else "Zeznanie złożone po terminie."
    return WynikTerminuZeznania(
        zdanie=zdanie,
        ostatni_dzien=f"{ostatni:%d.%m.%Y}",
        uznane=f"{uznane:%d.%m.%Y}",
        urzad=urzad,
    )


def _zapisz_wyjazd(k: Kontekst, p: ZapiszWyjazd) -> WynikWyjazdu:
    wyjazd = WyjazdPodatnika(dzien=p.dzien, zwykly_termin_7a=p.zwykly_termin_7a)
    wpis_id = usluga_zeznanie_termin.zapisz_wyjazd(k, p.rok, p.wspolnik_id, wyjazd)
    return WynikWyjazdu(id=wpis_id, zdanie=f"Zapisano wyjazd za granicę z dnia {p.dzien:%d.%m.%Y}.")


def _data(obliczenie: Obliczenie, klucz: str) -> date:
    wartosc = obliczenie.ustalenie(klucz).wartosc
    if not isinstance(wartosc, date):
        raise ValueError(f"Ustalenie {klucz} nie jest datą.")
    return wartosc


def _zdanie_terminu(w: WynikTerminuZeznania) -> str:
    return w.zdanie


def _zdanie_wyjazdu(w: WynikWyjazdu) -> str:
    return w.zdanie


_WYNIK_TERMINU = WynikKarta(
    zdanie=_zdanie_terminu,
    pola=(
        KolumnaWyniku(nazwa="ostatni_dzien", naglowek="Ostatni dzień złożenia i zapłaty"),
        KolumnaWyniku(nazwa="uznane", naglowek="Uznane za złożone"),
        KolumnaWyniku(nazwa="urzad", naglowek="Urząd skarbowy"),
    ),
)

type OperacjaZeznaniaTermin = Operacja[PokazTerminZeznania, WynikTerminuZeznania, Never, Never] | Operacja[
    ZapiszWyjazd, WynikWyjazdu, Never, Never
]

OPERACJE_TERMIN: tuple[OperacjaZeznaniaTermin, ...] = (
    Operacja(
        klucz="pit.zeznanie_termin",
        nazwa="Termin i urząd zeznania",
        opis="Liczy ostatni dzień złożenia i zapłaty, uznany dzień złożenia i urząd skarbowy. Nic nie zapisuje.",
        skutek=Skutek.ODCZYT,
        polecenie=PokazTerminZeznania,
        wykonaj=_pokaz,
        pola=(
            PoleWejscia(nazwa="rok", etykieta="Rok podatkowy"),
            PoleWejscia(nazwa="wspolnik_id", etykieta="Wspólnik", gdy=_GDY_WSPOLNIK),
            PoleWejscia(
                nazwa="zlozono",
                etykieta="Dzień złożenia zeznania",
                podpowiedz="Zostaw puste, gdy zeznania jeszcze nie złożono.",
                nieobowiazkowe=True,
            ),
            PoleWejscia(
                nazwa="rezydencja",
                etykieta="Rezydencja podatnika",
                nazwy=(
                    (Rezydencja.POLSKA, "Mieszka w Polsce"),
                    (Rezydencja.WYJECHAL, "Wyjechał z Polski w ciągu roku"),
                    (Rezydencja.OGRANICZONY, "Ograniczony obowiązek podatkowy"),
                ),
            ),
            PoleWejscia(
                nazwa="urzad_zagraniczny",
                etykieta="Kod urzędu dla osób zagranicznych",
                nieobowiazkowe=True,
            ),
        ),
        wynik=_WYNIK_TERMINU,
        dzien=_dzien_pokazu,
        dostepnosc=usluga_zeznanie_termin.dostepnosc_terminu,
    ),
    Operacja(
        klucz="pit.zeznanie_wyjazd_zapisz",
        nazwa="Wyjazd za granicę przed terminem zeznania",
        opis="Zapisuje dzień wyjazdu i wybór zwykłego terminu. Wpływa na termin i urząd zeznania.",
        skutek=Skutek.ZAPIS,
        polecenie=ZapiszWyjazd,
        wykonaj=_zapisz_wyjazd,
        pola=(
            PoleWejscia(nazwa="rok", etykieta="Rok podatkowy"),
            PoleWejscia(nazwa="wspolnik_id", etykieta="Wspólnik", gdy=_GDY_WSPOLNIK),
            PoleWejscia(nazwa="dzien", etykieta="Dzień wyjazdu z Polski"),
            PoleWejscia(
                nazwa="zwykly_termin_7a",
                etykieta="Zeznanie w zwykłym terminie (wybór z art. 6 ust. 3a albo 4g lub art. 29 ust. 4)",
            ),
        ),
        wynik=WynikKarta(zdanie=_zdanie_wyjazdu),
        # Cofnięcie idzie przez listę wpisów firmy (`rdzen.wpis_cofnij`), bo wyjazd to oświadczenie rdzenia.
        cofniecie="Wpis cofniesz i wpiszesz od nowa.",
        dzien=_dzien_zapisu,
        dostepnosc=usluga_zeznanie_termin.dostepnosc_terminu,
    ),
)
