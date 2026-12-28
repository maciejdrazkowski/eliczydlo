"""Stan podmiotu na dzień: to, co silnik sytuacji czyta, bez zapisu i bez wartości domyślnych.

Każde pole to odczyt z usługi domenowej, liczony najwyżej raz na wykrycie. Brak profilu daje formę `None`
(„nie wiemy”), a nie formę domyślną. Stan nie zapisuje niczego do bazy ani na dysk.
"""

from __future__ import annotations

import calendar
import sqlite3
from datetime import date, timedelta
from functools import cached_property

from eliczydlo.bank import rozrachunki as bank_rozrachunki
from eliczydlo.bledy import BladProgramuError
from eliczydlo.core.config import Konfiguracja
from eliczydlo.podatki import ordynacja as podatki_ordynacja
from eliczydlo.podatki import postepowania as podatki_postepowania
from eliczydlo.podatki import profil as podatki_profil
from eliczydlo.podatki import status_vat as podatki_status_vat
from eliczydlo.podatki import wplaty as podatki_wplaty
from eliczydlo.uslugi import decyzje_organu as uslugi_decyzje
from eliczydlo.uslugi import skrzynka as uslugi_skrzynka
from eliczydlo.uslugi import zaleglosci as uslugi_zaleglosci
from eliczydlo.uslugi import zawieszenie as uslugi_zawieszenie


def dzien_okresu(okres: str | None, dzisiaj: date) -> date:
    """Dzień, na który liczy się sytuację okresu: `RRRR-MM` to ostatni dzień miesiąca, `RRRR` to 31.12,
    brak okresu to dzisiaj."""
    if okres is None:
        return dzisiaj
    if len(okres) == 7:
        rok, miesiac = int(okres[:4]), int(okres[5:7])
        return date(rok, miesiac, calendar.monthrange(rok, miesiac)[1])
    return date(int(okres[:4]), 12, 31)


class Stan:
    """Odczyt stanu podmiotu dla jednego wykrycia albo jednego otwarcia karty."""

    def __init__(
        self,
        cfg: Konfiguracja,
        conn: sqlite3.Connection,
        dzisiaj: date,
        skrzynka: uslugi_skrzynka.Skrzynka | None = None,
    ) -> None:
        self.cfg = cfg
        self.conn = conn
        self.dzisiaj = dzisiaj
        self._skrzynka_podana = skrzynka
        self._formy: dict[date, str | None] = {}
        self._vat: dict[date, str] = {}

    @cached_property
    def zaleglosci(self) -> uslugi_zaleglosci.Zaleglosci:
        return uslugi_zaleglosci.zaleglosci(self.cfg, self.conn, dzisiaj=self.dzisiaj)

    @cached_property
    def decyzje(self) -> tuple[uslugi_decyzje.DecyzjaOrganu, ...]:
        return uslugi_decyzje.lista(self.conn)

    @cached_property
    def pisma(self) -> list[podatki_ordynacja.Pismo]:
        return podatki_ordynacja.lista_pism(self.conn)

    @cached_property
    def postepowania(self) -> list[podatki_postepowania.Wpis]:
        return podatki_postepowania.lista(self.conn)

    @cached_property
    def zawieszenia(self) -> list[uslugi_zawieszenie.Zawieszenie]:
        return uslugi_zawieszenie.lista(self.conn)

    @cached_property
    def wplaty_vat(self) -> list[podatki_wplaty.Wplata]:
        """Wpłaty VAT z ewidencji, z datami. Czytane raz dla całego stanu, a nie na każdy okres (ruling 19)."""
        return podatki_wplaty.lista(self.conn, rodzaj=podatki_wplaty.RODZAJ_VAT)

    @cached_property
    def rozrachunki(self) -> bank_rozrachunki.RaportRozrachunkow:
        return bank_rozrachunki.zbuduj_raport(self.conn, self.dzisiaj)

    @cached_property
    def skrzynka(self) -> uslugi_skrzynka.Skrzynka:
        if self._skrzynka_podana is not None:
            return self._skrzynka_podana
        return uslugi_skrzynka.skrzynka_pracy(self.cfg, self.conn, dzisiaj=self.dzisiaj)

    def forma_na(self, dzien: date) -> str | None:
        """Forma podmiotu na `dzien`: `sp_cywilna` i `sp_zoo` z configu, JDG z profilu. Brak profilu to `None`."""
        if dzien not in self._formy:
            self._formy[dzien] = self._forma(dzien)
        return self._formy[dzien]

    def _forma(self, dzien: date) -> str | None:
        if self.cfg.forma_prawna in ("sp_cywilna", "sp_zoo"):
            return self.cfg.forma_prawna
        profil = podatki_profil.na_dzien_albo_brak(self.conn, dzien)
        if profil is None:
            return None
        if profil.forma_opodatkowania == "ryczalt":
            return "jdg_ryczalt"
        if profil.forma_opodatkowania in ("liniowy", "skala"):
            return "jdg_kpir"
        return None

    def vat_na(self, dzien: date) -> str:
        """Status VAT na `dzien` z kartoteki, która go obejmuje: profilu JDG albo kartoteki spółki.

        Czyta `podatki.status_vat.na_dzien`, więc obie kartoteki są brane pod uwagę. Brak okresu obejmującego dzień
        albo odmowa programu to `nieustalony`. Status z konfiguracji nie wchodzi: to wartość domyślna."""
        if dzien not in self._vat:
            try:
                okres = podatki_status_vat.na_dzien(self.conn, dzien)
            except BladProgramuError:
                okres = None
            self._vat[dzien] = "nieustalony" if okres is None else okres.status_vat
        return self._vat[dzien]

    def vat_okresu(self, okres: str) -> str:
        """Status VAT okresu `RRRR-MM` dla pozycji JPK: `czynny`, gdy firma była czynna w którymkolwiek dniu miesiąca.

        Przy wyrejestrowaniu w środku miesiąca miesiąc ma dni czynności, więc obowiązek trwa, a status z ostatniego dnia
        by go nie pokazał. Dni sprawdzane są od końca, a pierwszy czynny decyduje. Gdy żaden dzień nie jest czynny, zostaje status
        ostatniego dnia okresu (np. zwolniony czy niezarejestrowany), a brak okresu to `nieustalony`."""
        ostatni = dzien_okresu(okres, self.dzisiaj)
        pierwszy = ostatni.replace(day=1)
        dzien = ostatni
        ostatni_status = self.vat_na(ostatni)
        while dzien >= pierwszy:
            if self.vat_na(dzien) == "czynny":
                return "czynny"
            dzien -= timedelta(days=1)
        return ostatni_status
