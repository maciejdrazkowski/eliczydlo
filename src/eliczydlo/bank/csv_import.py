"""Parser wyciągów bankowych w formacie CSV.

Właściciel nie ma jeszcze realnego wyciągu CSV (konto firmowe otwarte,
pierwszy wyciąg jeszcze nie nadszedł) — format banku jest więc NIEZNANY
z góry. Zamiast zgadywać jeden układ kolumn, mapowanie kolumn jest
PARAMETRYZOWALNE (`ProfilCSV`): każde pole modelu wskazuje nazwę kolumny
w nagłówku pliku źródłowego. `PROFIL_DOMYSLNY` to rozsądny punkt startu
(polskie nazwy kolumn spotykane w eksportach bankowości elektronicznej
PL — "Data operacji", "Kwota", "Opis" itd.), ale każdy realny wyciąg
najpewniej będzie wymagał własnego `ProfilCSV` dopasowanego do
rzeczywistego nagłówka.

Zgodnie z zasadą modułu (nigdy cichego pomijania): nagłówek pliku, który
nie zawiera WSZYSTKICH kolumn wymaganych przez wskazany profil, jest
błędem jawnym (`NieprawidloweDaneError` z kodem
`bank.csv_nieznany_naglowek`) z listą brakujących kolumn i pełną listą
kolumn faktycznie znalezionych w pliku — nie próbą "zgadnięcia"
najbliższego dopasowania.
"""

from __future__ import annotations

import csv
import io
import re
from dataclasses import dataclass, fields
from decimal import Decimal, InvalidOperation
from typing import Any

from eliczydlo.bank.model import PozycjaWyciagu
from eliczydlo.bank.rachunki import znormalizuj_rachunek_wlasny
from eliczydlo.bledy import NieprawidloweDaneError

#: ISO-8859-2 jest kodowaniem "totalnym" — każdy bajt 0x00-0xFF ma w nim
#: jakieś odwzorowanie — więc jako OSTATNIA próba w tej krotce zawsze się
#: powiedzie. Gałąź "żadne kodowanie nie pasuje" w `_dekoduj` jest przez to
#: w praktyce NIEOSIĄGALNA (patrz komentarz przy tym `raise`).
_KODOWANIA_DO_PROBY: tuple[str, ...] = ("utf-8-sig", "utf-8", "cp1250", "iso-8859-2")


@dataclass(frozen=True)
class ProfilCSV:
    """Mapowanie pól modelu na nazwy kolumn w nagłówku CSV.

    `kolumna_kwota_wplyw`/`kolumna_kwota_wyplyw`: część banków eksportuje
    JEDNĄ kolumnę kwoty (dodatnia/ujemna albo ze znakiem osobno), inne —
    DWIE osobne kolumny (uznania/obciążenia, zawsze nieujemne). Ustaw
    `kolumna_kwota` dla wariantu jednokolumnowego ALBO obie kolumny
    `kolumna_kwota_wplyw`/`kolumna_kwota_wyplyw` dla dwukolumnowego —
    nigdy oba warianty naraz."""

    nazwa: str
    kolumna_data_waluty: str
    kolumna_opis: str
    separator: str = ";"
    kolumna_kwota: str | None = None
    kolumna_kwota_wplyw: str | None = None
    kolumna_kwota_wyplyw: str | None = None
    kolumna_data_ksiegowania: str | None = None
    kolumna_saldo_po: str | None = None
    kolumna_kontrahent_nazwa: str | None = None
    kolumna_kontrahent_rachunek: str | None = None
    kolumna_referencja: str | None = None
    kolumna_rachunek_wlasny: str | None = None
    #: Używane, gdy plik CSV sam nie zawiera kolumny z numerem rachunku
    #: własnego (typowe — bank identyfikuje rachunek nazwą pliku/metadanymi
    #: eksportu, nie kolumną w środku) — wtedy wołający podaje go jawnie
    #: przy `parsuj` (parametr `rachunek_wlasny_domyslny`).
    format_daty: str = "%Y-%m-%d"
    format_kwoty_przecinek: bool = True  # "1234,56" (PL) zamiast "1234.56"
    #: Profil z konfiguracji: każda nazwana kolumna musi być w nagłówku. Profil domyślny jest pobłażliwy
    #: (kolumny opcjonalne mogą być nieobecne), więc tej flagi nie ustawia się w config.toml.
    wszystkie_kolumny_w_naglowku: bool = False

    def __post_init__(self) -> None:
        if len(self.separator) != 1:
            # Csv.DictReader przyjmuje dokładnie jeden znak; dłuższy separator to TypeError zamiast odmowy profilu.
            raise ValueError(f"Profil {self.nazwa!r}: separator ma jeden znak, a jest {self.separator!r}.")
        ma_jedna = self.kolumna_kwota is not None
        ma_dwie = self.kolumna_kwota_wplyw is not None or self.kolumna_kwota_wyplyw is not None
        if ma_jedna == ma_dwie:
            raise ValueError(
                f"Profil {self.nazwa!r}: podaj ALBO kolumna_kwota, ALBO obie "
                "kolumna_kwota_wplyw/kolumna_kwota_wyplyw — nie oba warianty naraz i nie żaden."
            )
        if ma_dwie and (self.kolumna_kwota_wplyw is None or self.kolumna_kwota_wyplyw is None):
            raise ValueError(
                f"Profil {self.nazwa!r}: wariant dwukolumnowy wymaga OBU "
                "kolumna_kwota_wplyw i kolumna_kwota_wyplyw."
            )

    def nazwane_kolumny(self) -> tuple[str, ...]:
        """Każda kolumna, którą profil nazywa. Profil z konfiguracji wymaga ich wszystkich w nagłówku pliku."""
        nazwy = (
            self.kolumna_data_waluty,
            self.kolumna_data_ksiegowania,
            self.kolumna_opis,
            self.kolumna_kwota,
            self.kolumna_kwota_wplyw,
            self.kolumna_kwota_wyplyw,
            self.kolumna_saldo_po,
            self.kolumna_kontrahent_nazwa,
            self.kolumna_kontrahent_rachunek,
            self.kolumna_referencja,
            self.kolumna_rachunek_wlasny,
        )
        return tuple(k for k in nazwy if k)

    def wymagane_kolumny(self) -> tuple[str, ...]:
        wymagane = [self.kolumna_data_waluty, self.kolumna_opis]
        wymagane += [self.kolumna_kwota] if self.kolumna_kwota else []
        # `__post_init__` gwarantuje, że te dwa pola są ustawione RAZEM
        # (wariant dwukolumnowy) albo oba `None` — straż na obu, nie
        # tylko pierwszym, żeby mypy widział to samo, co już wymusza
        # `__post_init__`, zamiast fałszywie dopuszczać `str | None`.
        if self.kolumna_kwota_wplyw and self.kolumna_kwota_wyplyw:
            wymagane += [self.kolumna_kwota_wplyw, self.kolumna_kwota_wyplyw]
        return tuple(k for k in wymagane if k)


#: Profil domyślny — nazwy kolumn wzorowane na typowych eksportach
#: bankowości elektronicznej PL (jedna kolumna kwoty ze znakiem).
#: Świadomie NIE dopasowany do żadnego konkretnego banku — właściciel
#: nie ma jeszcze realnego wyciągu (patrz docstring modułu); pierwszy
#: realny plik najpewniej wymusi własny `ProfilCSV`.
PROFIL_DOMYSLNY = ProfilCSV(
    nazwa="domyslny",
    kolumna_data_waluty="Data operacji",
    kolumna_data_ksiegowania="Data księgowania",
    kolumna_opis="Opis operacji",
    kolumna_kwota="Kwota",
    kolumna_saldo_po="Saldo po operacji",
    kolumna_kontrahent_nazwa="Nazwa kontrahenta",
    kolumna_kontrahent_rachunek="Rachunek kontrahenta",
    kolumna_referencja="Nr referencyjny",
    separator=";",
)


_POLA_PROFILU_Z_KONFIGURACJI = frozenset(
    f.name for f in fields(ProfilCSV) if f.name not in ("nazwa", "wszystkie_kolumny_w_naglowku")
)
_WYMAGANE_POLA_PROFILU = ("kolumna_data_waluty", "kolumna_opis")


def profil_z_sekcji(sekcja: dict[str, Any] | None) -> ProfilCSV:
    """Profil z sekcji `[bank_csv]` config.toml; bez sekcji — `PROFIL_DOMYSLNY`.

    Nieznany klucz, zły typ wartości albo układ kolumn, którego `ProfilCSV` nie przyjmuje, to
    odmowa z nazwą klucza (kod `bank.csv_profil`). Cicha zmiana na profil domyślny nie wchodzi w grę:
    wyciąg z innymi kolumnami i tak byłby odrzucony, ale z mylniejszym komunikatem."""
    if sekcja is None:
        return PROFIL_DOMYSLNY
    nieznane = sorted(set(sekcja) - _POLA_PROFILU_Z_KONFIGURACJI)
    if nieznane:
        raise NieprawidloweDaneError(
            f"config.toml [bank_csv]: nieznane klucze {nieznane}. "
            f"Dozwolone: {sorted(_POLA_PROFILU_Z_KONFIGURACJI)}.", kod="bank.csv_profil",
        )
    brakujace = [k for k in _WYMAGANE_POLA_PROFILU if k not in sekcja]
    if brakujace:
        raise NieprawidloweDaneError(
            f"config.toml [bank_csv]: brak wymaganych kluczy {brakujace}.", kod="bank.csv_profil",
        )
    for klucz, wartosc in sekcja.items():
        poprawny = isinstance(wartosc, bool) if klucz == "format_kwoty_przecinek" else isinstance(wartosc, str)
        if not poprawny:
            raise NieprawidloweDaneError(
                f"config.toml [bank_csv] {klucz}: zły typ wartości {wartosc!r}.", kod="bank.csv_profil",
            )
    kwargs: dict[str, Any] = dict(sekcja)
    try:
        return ProfilCSV(nazwa="konfiguracja", wszystkie_kolumny_w_naglowku=True, **kwargs)
    except ValueError as exc:
        raise NieprawidloweDaneError(f"config.toml [bank_csv]: {exc}", kod="bank.csv_profil") from exc


def _dekoduj(zawartosc: bytes | str) -> str:
    if isinstance(zawartosc, str):
        return zawartosc
    bledy: list[str] = []
    for kodowanie in _KODOWANIA_DO_PROBY:
        try:
            return zawartosc.decode(kodowanie)
        except UnicodeDecodeError as exc:
            bledy.append(f"{kodowanie}: {exc}")
    # Świadoma asekuracja, NIE testowalne zachowanie: ISO-8859-2 (ostatnia
    # próba wyżej) akceptuje każdy bajt, więc ta linia nigdy dziś nie
    # wykonuje się dla żadnych realnych danych wejściowych — bajty, których
    # żadne z wcześniejszych kodowań nie zaakceptuje, i tak przejdą przez
    # ISO-8859-2 (ewentualnie jako gibberish) i trafią do parsowania CSV,
    # gdzie brak dopasowania nagłówka/wiersza da błąd STRUKTURALNY zamiast
    # kodowego. Zostawiona na wypadek przyszłej zmiany `_KODOWANIA_DO_PROBY`.
    raise NieprawidloweDaneError(  # pragma: no cover — patrz komentarz wyżej
        "Nie udało się zdekodować pliku CSV żadnym ze znanych kodowań "
        f"({', '.join(_KODOWANIA_DO_PROBY)}):\n" + "\n".join(bledy), kod="bank.csv_nieznany_naglowek",
    )


def _parsuj_date(tekst: str, format_daty: str, nr_wiersza: int, surowy_wiersz: str) -> str:
    import datetime

    tekst = tekst.strip()
    try:
        return datetime.datetime.strptime(tekst, format_daty).date().isoformat()
    except ValueError as exc:
        raise NieprawidloweDaneError(
            f"Wiersz {nr_wiersza}: nie udało się sparsować daty {tekst!r} wg formatu "
            f"{format_daty!r}: {exc}. Treść wiersza: {surowy_wiersz!r}", kod="bank.csv_zly_wiersz"
        ) from exc


def _parsuj_kwote(tekst: str, przecinek: bool, nr_wiersza: int, surowy_wiersz: str) -> Decimal:
    tekst = tekst.strip().replace(" ", "").replace("\xa0", "")
    if przecinek:
        # Format przecinkowy (PL): przecinek to ZAWSZE separator dziesiętny,
        # kropka (jeśli w ogóle jest) to separator tysięcy PRZED przecinkiem
        # ("1.234,56"). Wartość, która nie da się jednoznacznie odczytać w
        # tym kształcie (kropka PO przecinku — anglosaskie "1,234.56"; więcej
        # niż jeden przecinek; sama kropka bez żadnego przecinka) jest
        # odmową, nie zgadywaniem — inaczej cichy błąd rzędu wielkości
        # (patrz historia tej funkcji: "1,234.56" dawało kiedyś 1.23456).
        liczba_przecinkow = tekst.count(",")
        if liczba_przecinkow > 1:
            raise NieprawidloweDaneError(
                f"Wiersz {nr_wiersza}: kwota {tekst!r} zawiera więcej niż jeden przecinek — nie do "
                "pogodzenia z zadeklarowanym formatem przecinkowym (format_kwoty_przecinek=True). "
                f"Treść wiersza: {surowy_wiersz!r}", kod="bank.csv_zly_wiersz"
            )
        if liczba_przecinkow == 1:
            if "." in tekst[tekst.index(","):]:
                raise NieprawidloweDaneError(
                    f"Wiersz {nr_wiersza}: kwota {tekst!r} ma kropkę PO przecinku — wygląda na format "
                    "anglosaski (kropka jako separator dziesiętny), niezgodny z zadeklarowanym "
                    f"formatem przecinkowym (format_kwoty_przecinek=True). Treść wiersza: {surowy_wiersz!r}",
                    kod="bank.csv_zly_wiersz",
                )
            tekst = tekst.replace(".", "").replace(",", ".")
        elif "." in tekst:
            raise NieprawidloweDaneError(
                f"Wiersz {nr_wiersza}: kwota {tekst!r} zawiera kropkę, ale żadnego przecinka — przy "
                "zadeklarowanym formacie przecinkowym (format_kwoty_przecinek=True) nie da się "
                "rozstrzygnąć, czy kropka jest separatorem tysięcy czy dziesiętnym. "
                f"Treść wiersza: {surowy_wiersz!r}", kod="bank.csv_zly_wiersz"
            )
    try:
        return Decimal(tekst)
    except InvalidOperation as exc:
        raise NieprawidloweDaneError(
            f"Wiersz {nr_wiersza}: nie udało się sparsować kwoty {tekst!r}. Treść wiersza: {surowy_wiersz!r}",
            kod="bank.csv_zly_wiersz",
        ) from exc


def parsuj(
    zawartosc: bytes | str,
    zrodlo_pliku: str,
    profil: ProfilCSV = PROFIL_DOMYSLNY,
    rachunek_wlasny_domyslny: str | None = None,
) -> list[PozycjaWyciagu]:
    """Parsuje treść pliku CSV wg `profil` na listę `PozycjaWyciagu`.

    Rzuca `NieprawidloweDaneError` z kodem `bank.csv_nieznany_naglowek`,
    jeśli nagłówek nie zawiera wszystkich kolumn wymaganych przez
    `profil` — nigdy nie próbuje dopasować "najbliższego" nagłówka po
    cichu. Rzuca `NieprawidloweDaneError` z kodem `bank.csv_zly_wiersz`,
    numerem wiersza i jego treścią przy każdym wierszu niemożliwym do
    zinterpretowania (data/kwota nie do sparsowania) — nigdy nie pomija
    wiersza przez `continue`."""
    tekst = _dekoduj(zawartosc)
    czytnik = csv.DictReader(io.StringIO(tekst), delimiter=profil.separator)
    naglowek = czytnik.fieldnames or []
    wymagane = profil.nazwane_kolumny() if profil.wszystkie_kolumny_w_naglowku else profil.wymagane_kolumny()
    brakujace = [k for k in wymagane if k not in naglowek]
    if brakujace:
        raise NieprawidloweDaneError(
            f"Nagłówek CSV nie zawiera kolumn wymaganych przez profil {profil.nazwa!r}: "
            f"{brakujace}. Kolumny znalezione w pliku: {list(naglowek)}.", kod="bank.csv_nieznany_naglowek",
        )

    pozycje: list[PozycjaWyciagu] = []
    for nr_wiersza, wiersz in enumerate(czytnik, start=2):  # wiersz 1 = nagłówek
        surowy = ",".join(f"{k}={v}" for k, v in wiersz.items())
        # DictReader wkłada pola ponad nagłówek pod kluczem None, a brakujące
        # pola ustawia na None. Oba przypadki to wiersz, którego kolumn nie da
        # się pewnie przypisać (np. niezacytowany średnik w opisie), więc odmowa
        # z numerem wiersza, a nie AttributeError ani cicho zgubione pole.
        if None in wiersz:
            raise NieprawidloweDaneError(
                f"Wiersz {nr_wiersza}: więcej pól niż kolumn w nagłówku (niezacytowany separator?). "
                f"Treść wiersza: {surowy!r}", kod="bank.csv_zly_wiersz"
            )
        if any(v is None for v in wiersz.values()):
            raise NieprawidloweDaneError(
                f"Wiersz {nr_wiersza}: mniej pól niż kolumn w nagłówku (wiersz podsumowania albo ucięty eksport?). "
                f"Treść wiersza: {surowy!r}", kod="bank.csv_zly_wiersz"
            )

        if profil.kolumna_kwota:
            kwota = _parsuj_kwote(wiersz[profil.kolumna_kwota], profil.format_kwoty_przecinek, nr_wiersza, surowy)
        else:
            assert profil.kolumna_kwota_wplyw and profil.kolumna_kwota_wyplyw
            wplyw_tekst = (wiersz[profil.kolumna_kwota_wplyw] or "").strip()
            wyplyw_tekst = (wiersz[profil.kolumna_kwota_wyplyw] or "").strip()
            wplyw = _parsuj_kwote(wplyw_tekst, profil.format_kwoty_przecinek, nr_wiersza, surowy) if wplyw_tekst else Decimal("0")
            wyplyw = _parsuj_kwote(wyplyw_tekst, profil.format_kwoty_przecinek, nr_wiersza, surowy) if wyplyw_tekst else Decimal("0")
            if wplyw and wyplyw:
                raise NieprawidloweDaneError(
                    f"Wiersz {nr_wiersza}: wypełnione ZARÓWNO kolumna wpływu jak i wypływu — "
                    f"niejednoznaczne. Treść wiersza: {surowy!r}", kod="bank.csv_zly_wiersz"
                )
            # Obie kolumny są z definicji nieujemne: obciążenie zapisane jako -50,00 w kolumnie
            # wypływu dałoby wpływ +50 przy kwota = wplyw - wyplyw.
            if wplyw < 0 or wyplyw < 0:
                raise NieprawidloweDaneError(
                    f"Wiersz {nr_wiersza}: kwota w kolumnie wpływu albo wypływu jest ujemna. "
                    f"W tym wariancie kierunek daje kolumna, a nie znak. Treść wiersza: {surowy!r}",
                    kod="bank.csv_zly_wiersz",
                )
            kwota = wplyw - wyplyw

        data_waluty = _parsuj_date(wiersz[profil.kolumna_data_waluty], profil.format_daty, nr_wiersza, surowy)
        data_ksiegowania = None
        if profil.kolumna_data_ksiegowania and wiersz.get(profil.kolumna_data_ksiegowania):
            data_ksiegowania = _parsuj_date(
                wiersz[profil.kolumna_data_ksiegowania], profil.format_daty, nr_wiersza, surowy
            )

        saldo_po = None
        if profil.kolumna_saldo_po and wiersz.get(profil.kolumna_saldo_po):
            saldo_po = _parsuj_kwote(wiersz[profil.kolumna_saldo_po], profil.format_kwoty_przecinek, nr_wiersza, surowy)

        rachunek_wlasny = rachunek_wlasny_domyslny
        if profil.kolumna_rachunek_wlasny:
            rachunek_wlasny = (wiersz.get(profil.kolumna_rachunek_wlasny) or rachunek_wlasny_domyslny)
        if not rachunek_wlasny:
            raise NieprawidloweDaneError(
                f"Wiersz {nr_wiersza}: brak numeru rachunku własnego — podaj kolumnę w profilu "
                "(kolumna_rachunek_wlasny) albo parametr rachunek_wlasny_domyslny. "
                f"Treść wiersza: {surowy!r}", kod="bank.csv_brak_rachunku"
            )

        opis = re.sub(r"\s+", " ", (wiersz.get(profil.kolumna_opis) or "")).strip()

        pozycje.append(
            PozycjaWyciagu(
                rachunek_wlasny=znormalizuj_rachunek_wlasny(rachunek_wlasny),
                data_waluty=data_waluty,
                data_ksiegowania=data_ksiegowania,
                kwota=kwota,
                saldo_po=saldo_po,
                opis=opis,
                kontrahent_nazwa=(wiersz.get(profil.kolumna_kontrahent_nazwa) or None) if profil.kolumna_kontrahent_nazwa else None,
                kontrahent_rachunek=(wiersz.get(profil.kolumna_kontrahent_rachunek) or None) if profil.kolumna_kontrahent_rachunek else None,
                nr_referencyjny_banku=(wiersz.get(profil.kolumna_referencja) or None) if profil.kolumna_referencja else None,
                zrodlo_pliku=zrodlo_pliku,
                typ_zrodla="csv",
            )
        )
    return pozycje
