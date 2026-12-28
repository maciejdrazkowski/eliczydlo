"""Napisy formularza faktury sprzedaży -> `DaneFaktury` / `PozycjaFaktury`.

Jedno miejsce, które zamienia to, co wpisał człowiek (okno, wiersz
poleceń, strona), na dane faktury. Przed krokiem 2.0 ta sama konwersja
stała w `gui/kreator_faktury.py` i w `__main__.py` osobno, z różnicami
(przycinanie, pola wymagane, odczyt liczb, odmowy), a strona dołożyłaby
trzecią kopię. Teraz wszystkie trzy wołają ten moduł, a reguła 19 testu
architektury pilnuje, żeby nikt poza `faktury/**` i tym plikiem nie
konstruował `DaneFaktury`, `PozycjaFaktury` ani `Podmiot`.

Zasady (AGENTS.md, reguła 5 — program nie zgaduje):

- Brak wymaganego pola to ODMOWA z komunikatem po polsku, który nazywa
  pole (`BladFormularzaFakturyError`), nigdy wartość domyślna. Wymagane
  jest to, co generator FA(3) ZAWSZE emituje, a schemat (`TZnakowy`,
  `TZnakowy512`: `minLength 1`) odrzuca puste: nazwa i NIP obu stron,
  `AdresL1` i `AdresL2` obu stron, miejsce wystawienia, nazwa i jednostka
  miary pozycji. Schemat oznacza `AdresL2`, `P_1M`, `P_7`, `P_8A` jako
  `minOccurs="0"`, ale `faktury.fa3.buduj_fa3` pisze je bezwarunkowo, a
  pusty element łamie `minLength` — więc w praktyce są wymagane.
- Walidacja idzie z wyprzedzeniem: `przygotuj_dane_faktury` sprawdza
  wszystko ZANIM `faktury.wystaw` zarezerwuje numer, bo wywołanie
  `zbuduj_dane(numer)` stoi dopiero PO rezerwacji. Błąd z
  `DaneFaktury.__post_init__` (np. stawka niezgodna z trybem VAT) wychodził
  wcześniej jako ślad stosu ze szkicem zostawionym w bazie.
- Kwoty i ilości to wyłącznie `Decimal` (`core.kwoty.parsuj_kwote`), bez
  `float`; `NaN` i nieskończoność są odrzucane (`NaN` dawał
  `decimal.InvalidOperation`, nie `ValueError`).
- Wszystkie napisy są przycinane (`strip`). Domyślne daty („dziś”, data
  sprzedaży = data wystawienia) to decyzja wołającego, nie tej funkcji.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import date
from typing import TYPE_CHECKING, Any

from eliczydlo.bledy import (
    BladFormularzaFakturyError,
    BladProgramuError,
    KonfiguracjaError,
    NieprawidloweDaneError,
    PodatkiError,
)
from eliczydlo.core import config as core_config
from eliczydlo.core.kwoty import formatuj_kwote, parsuj_kwote
from eliczydlo.core.stop_9a import sprawdz as stop_9a_sprawdz
from eliczydlo.oss import sprzedaz as oss_sprzedaz
from eliczydlo.oss.model import OssPozycja
from eliczydlo.uslugi import zwolnienie_vat as uslugi_zwolnienie_vat
from eliczydlo.faktury.model import (
    DaneFaktury,
    KursNbp,
    dzien_powstania_kursu_pit,
    dzien_powstania_kursu_vat,
    podsumuj_pozycje,
    ROLA_PODMIOT3_GV,
    ROLA_PODMIOT3_JST,
    podmioty_znacznika,
    Podmiot,
    PodmiotTrzeci,
    PozycjaFaktury,
    RodzajIdentyfikatora,
    TrybVAT,
    sprawdz_fakture_do_paragonu,
)

if TYPE_CHECKING:
    import sqlite3

    # `Decimal` tylko dla adnotacji (reguła 3: `klienci/**` nie importuje
    # `decimal` w czasie działania; liczby powstają w `core.kwoty`).
    from decimal import Decimal

    from eliczydlo.core.config import Konfiguracja

#: Granice długości ze schematu FA(3) (`schemat_FA(3)_v1-0E.xsd`):
# `TZnakowy512` (nazwa podmiotu, `AdresL1/L2`, `P_7`) i `TZnakowy`
#: (`P_1M`, `P_8A`, 256 znaków). Dłuższy napis odrzuciłby dopiero walidator
#: XSD, po rezerwacji numeru.
_MAKS_512 = 512
_MAKS_256 = 256

_TRYBY_VAT: tuple[TrybVAT, ...] = ("vat", "zwolniony_113")
_RODZAJE_IDENTYFIKATORA: dict[str, RodzajIdentyfikatora] = {
    "nip": "nip",
    "vat_ue": "vat_ue",
    "nr_id": "nr_id",
    "brak_id": "brak_id",
}

_ZALACZNIK_15_TAK = frozenset({"1", "tak", "true"})
_ZALACZNIK_15_NIE = frozenset({"0", "nie", "false"})

_WZORZEC_DATY = re.compile(r"\d{4}-\d{2}-\d{2}")


@dataclass(frozen=True)
class WierszPozycji:
    """Jeden wiersz pozycji faktury tak, jak go wpisano. `zalacznik_15`:
    `bool` (pole wyboru w oknie i na stronie) albo napis `1/tak/true`,
    `0/nie/false` (wiersz poleceń); `None` = nie zaznaczono (domyślnie
    nie — to decyzja podatnika, program jej nie podpowiada).

    `towar_zal15`: `"towar"` albo `"usluga"` (wiersz poleceń: klucz `rodzaj` w `--pozycja`; okno, strona:
    wybór), puste albo `None` = nie podano. Program nie zgaduje rodzaju."""

    nazwa: str
    ilosc: str
    jm: str
    cena_netto: str
    stawka_vat: str
    zalacznik_15: bool | str | None = None
    #: Oznaczenie OSS (`wsto`, `tbe`, `poza_oss`) i stawka państwa konsumenta ze źródłem, jak
    #: wpisane. Puste trzy pola to pozycja poza OSS; stawka bez rodzaju to odmowa.
    oss_rodzaj: str | None = None
    oss_stawka_panstwa: str | None = None
    oss_zrodlo_stawki: str | None = None
    towar_zal15: str | None = None


@dataclass(frozen=True)
class PolaFaktury:
    """Nagłówek faktury w napisach (albo gotowych datach) z formularza.

    Sprzedawcę (NIP i nazwa) bierze wołający z konfiguracji podmiotu
    (`sprzedawca_z_konfiguracji`). `termin_platnosci` `None` albo pusty
    napis = brak terminu (element `Platnosc/TerminPlatnosci` nie powstaje)."""

    data_wystawienia: str | date
    #: Pusta (`None` albo pusty napis) to data wystawienia, jak w CLI. Przy usłudze okresowej pusta data
    #: to odmowa: przychód powstaje na koniec okresu i program nie zgaduje tej daty.
    data_sprzedazy: str | date | None
    miejsce_wystawienia: str
    sprzedawca_nip: str
    sprzedawca_nazwa: str
    sprzedawca_adres_l1: str
    sprzedawca_adres_l2: str
    nabywca_nip: str
    nabywca_nazwa: str
    nabywca_adres_l1: str
    nabywca_adres_l2: str
    tryb_vat: str
    usluga_budowlana: bool = False
    #: Usługa z art. 19a ust. 5 pkt 4 (najem, dzierżawa, obsługa biurowa i podobne). Wymaga terminu płatności.
    usluga_art19a_5pkt4: bool = False
    #: Usługa rozliczana w okresach rozliczeniowych (art. 14 ust. 1e PIT): przychód na koniec okresu.
    usluga_okresowa: bool = False
    #: Dostawa własnego środka trwałego (art. 113 ust. 2 pkt 3): `None` to brak odpowiedzi, nie „nie”.
    dostawa_srodka_trwalego: bool | None = None
    #: Usługa albo dostawa z art. 19a ust. 3 i 4 rozliczana okresami: człowiek wskazuje ją jawnie. Wymaga okresu od i do.
    usluga_art19a_ust3_4: bool = False
    #: Potwierdzenie wywozu poza UE dla eksportu 0 EX do nabywcy z UE (art. 2 pkt 8 lit. a ustawy o VAT).
    potwierdzenie_wywozu: bool = False
    #: Okres rozliczeniowy usługi z art. 19a ust. 5 pkt 4 (`OkresFa`): jawny początek i koniec. Puste to brak okresu.
    okres_od: str | date | None = None
    okres_do: str | date | None = None
    termin_platnosci: str | date | None = None
    #: Waluta faktury (`Fa/KodWaluty`). "PLN" = faktura krajowa, bez kursów.
    waluta: str = "PLN"
    #: Kod kraju nabywcy i rodzaj jego identyfikatora (`nip`, `vat_ue`, `nr_id`, `brak_id`).
    #: `brak_id` to krajowy nabywca bez NIP: pole NIP zostaje puste.
    nabywca_kod_kraju: str = "PL"
    nabywca_rodzaj_id: str = "nip"
    #: Faktura do paragonu (oznaczenie FP): sprzedaż jest już w raporcie kasy, więc nie wchodzi
    #: do sum deklaracji. Dla każdego nabywcy (NIP, VAT UE, identyfikator spoza UE, konsument `brak_id`).
    #: W trybie `vat` stawki 23, 8, 5 i 0 % (tyle niesie raport kasy); w `zwolniony_113` stawka `zw`.
    #: Inna stawka to odmowa przed numerem.
    faktura_do_paragonu: bool = False
    #: Kod państwa, w którym sprzedaż jest zwolniona w procedurze SME (art. 113b ust. 1). Pusty to
    #: zwykła faktura. Numer EX i zgodność z profilem sprawdza `uslugi.sme` przed numerem.
    zwolnienie_sme_kraj: str | None = None
    #: Kurs NBP do VAT (art. 31a ustawy o VAT) i kurs do KPiR (art. 11a ustawy
    #: o PIT): kurs, numer tabeli i data publikacji, każde jako napis z formularza.
    #: Zatwierdza je wysyłający (okno, strona, CLI) — program ich nie wpisuje.
    kurs_vat: str | None = None
    tabela_vat: str | None = None
    data_publikacji_vat: str | date | None = None
    kurs_pit: str | None = None
    tabela_pit: str | None = None
    data_publikacji_pit: str | date | None = None
    #: Czy nabywca rozlicza podatek („odwrotne obciążenie”): „tak”/„nie” albo bool. Wymagane przy np I,
    #: przy innych stawkach puste. Program nie zgaduje tego za człowieka.
    nabywca_rozlicza_podatek: str | bool | None = None
    #: Czy wystawiający jest pośrednikiem w uproszczonej procedurze trójstronnej: „tak”/„nie”. Wymagane przy WDT,
    #: przy innych stawkach puste.
    vat_ue_posrednik: str | bool | None = None
    #: Znacznik JST (`Podmiot2/JST`): „tak”/„nie”. Odpowiedź wymagana przy każdej fakturze (brak to odmowa),
    #: bo bez niej XML zgadywałby urzędowy znacznik. „tak” wymaga Podmiot3 z rolą 8 (`jst_nip`, `jst_nazwa`).
    jst: str | bool | None = None
    jst_nip: str | None = None
    jst_nazwa: str | None = None
    #: Znacznik członka grupy VAT (`Podmiot2/GV`): jak `jst`, z Podmiot3 z rolą 10 (`gv_nip`, `gv_nazwa`).
    gv: str | bool | None = None
    gv_nip: str | None = None
    gv_nazwa: str | None = None
    #: Numer VAT UE ostatniego w kolejności podatnika. Tylko z pośrednikiem (art. 136 ust. 1 pkt 4).
    vat_ue_ostatni: str | None = None


_TAK_NIE: dict[str, bool] = {"tak": True, "nie": False, "1": True, "0": False}


def _znacznik_podmiotu(
    znacznik: str,
    odpowiedz: str | bool | None,
    nip: str | None,
    nazwa: str | None,
    rola: int,
    opis: str,
) -> tuple[bool, tuple[PodmiotTrzeci, ...]]:
    """Znacznik JST albo GV z formularza i jego Podmiot3. Odpowiedź jest wymagana: brak to odmowa, nigdy „nie”.
    „tak” wymaga NIP i nazwy podmiotu z rolą `rola`, a „nie” nie dopuszcza ich wpisania (pole dotyczy wyłącznie
    faktury dla tej jednostki)."""
    wybor = _tak_nie(f"znacznik {znacznik}", odpowiedz)
    if wybor is None:
        raise BladFormularzaFakturyError(
            f"znacznik {znacznik}",
            f"czy faktura dotyczy {opis}: podaj „tak” albo „nie”. Program tego nie zgaduje.")
    # Pola z napisami nazywa ten formularz (błąd wskazuje pole); regułę tak/nie stosuje `podmioty_znacznika`,
    # tą samą co szablon cykliczny.
    if wybor:
        nip = _tekst(f"NIP podmiotu trzeciego ({znacznik})", nip or "")
        nazwa = _tekst(f"nazwa podmiotu trzeciego ({znacznik})", nazwa or "", maks=_MAKS_512)
    try:
        podmioty = podmioty_znacznika(wybor, nip or "", nazwa or "", rola, opis)
    except ValueError as e:
        raise BladFormularzaFakturyError(f"podmiot trzeci ({znacznik})", str(e)) from e
    return wybor, podmioty


def _tak_nie(pole: str, wartosc: str | bool | None) -> bool | None:
    """„tak”/„nie” z formularza (albo bool) albo `None` przy pustym polu."""
    if wartosc is None or isinstance(wartosc, bool):
        return wartosc
    if not isinstance(wartosc, str):
        raise BladFormularzaFakturyError(pole, f"oczekiwano „tak” albo „nie”, otrzymano {type(wartosc).__name__}.")
    tekst = wartosc.strip().lower()
    if not tekst:
        return None
    if tekst not in _TAK_NIE:
        raise BladFormularzaFakturyError(pole, f"musi być „tak” albo „nie”, otrzymano {wartosc!r}.")
    return _TAK_NIE[tekst]


def sprzedawca_z_konfiguracji(cfg: Konfiguracja) -> tuple[str, str]:
    """`(NIP, nazwa)` sprzedawcy z `config.toml` albo odmowa. Brak nazwy
    w configu to odmowa (`Konfiguracja.firma_nazwa`), nie pusty napis."""
    try:
        return cfg.firma_nip, cfg.firma_nazwa
    except (KonfiguracjaError, KeyError) as e:
        raise BladFormularzaFakturyError("sprzedawca", f"brak danych firmy w konfiguracji: {e}") from e


def _tekst(pole: str, wartosc: str, *, maks: int | None = None, pozycja: int | None = None) -> str:
    """Wymagany napis: przycięty, niepusty, w granicach schematu."""
    if not isinstance(wartosc, str):
        raise BladFormularzaFakturyError(
            pole, f"oczekiwano tekstu, otrzymano {type(wartosc).__name__}.", pozycja=pozycja)
    wynik = wartosc.strip()
    if not wynik:
        raise BladFormularzaFakturyError(pole, "pole jest wymagane i nie może być puste.", pozycja=pozycja)
    if maks is not None and len(wynik) > maks:
        raise BladFormularzaFakturyError(
            pole, f"za długie ({len(wynik)} znaków, schemat FA(3) dopuszcza {maks}).", pozycja=pozycja)
    return wynik


def _data_opcjonalna(pole: str, wartosc: str | date | None) -> date | None:
    """Data, której brak to `None`, a nie domyślna wartość: program nie zgaduje okresu."""
    if wartosc is None:
        return None
    if isinstance(wartosc, str) and not wartosc.strip():
        return None
    return _data(pole, wartosc)


def _data(pole: str, wartosc: str | date) -> date:
    if isinstance(wartosc, date):
        return wartosc
    if not isinstance(wartosc, str):
        raise BladFormularzaFakturyError(pole, f"oczekiwano daty, otrzymano {type(wartosc).__name__}.")
    tekst = wartosc.strip()
    if not tekst:
        raise BladFormularzaFakturyError(pole, "pole jest wymagane i nie może być puste.")
    try:
        if not _WZORZEC_DATY.fullmatch(tekst):
            raise ValueError
        return date.fromisoformat(tekst)
    except ValueError:
        raise BladFormularzaFakturyError(
            pole, f"„{wartosc}” nie jest datą w zapisie RRRR-MM-DD.") from None


def _liczba(pole: str, tekst: str, *, pozycja: int) -> Decimal:
    if isinstance(tekst, str) and not tekst.strip():
        raise BladFormularzaFakturyError(pole, "pole jest wymagane i nie może być puste.", pozycja=pozycja)
    try:
        wartosc = parsuj_kwote(tekst)
    except NieprawidloweDaneError as e:
        raise BladFormularzaFakturyError(
            pole,
            f"„{tekst}” nie jest liczbą — pole „{pole}” musi być liczbą, "
            "np. „1 234,56” albo „1234.56”.",
            pozycja=pozycja,) from e
    if not wartosc.is_finite():
        raise BladFormularzaFakturyError(
            pole,
            f"„{tekst}” nie jest liczbą skończoną — pole „{pole}” musi być liczbą skończoną.",
            pozycja=pozycja,)
    return wartosc


def znacznik_zalacznika_15_znany(tekst: str) -> bool:
    """Czy napis to znacznik załącznika nr 15, który formularz zna (`tak`, `nie`, `1`, `0`, `true`, `false`),
    albo pusty znacznik, czyli załącznik nie podany. Wiersz poleceń tym rozpoznaje dawny zapis z dwukropkami."""
    znormalizowany = tekst.strip().lower()
    return not znormalizowany or znormalizowany in _ZALACZNIK_15_TAK or znormalizowany in _ZALACZNIK_15_NIE


def _zalacznik_15(wartosc: bool | str | None, *, pozycja: int) -> bool:
    if wartosc is None:
        return False
    if isinstance(wartosc, bool):
        return wartosc
    if isinstance(wartosc, str):
        znormalizowany = wartosc.strip().lower()
        if znormalizowany in _ZALACZNIK_15_TAK:
            return True
        if znormalizowany in _ZALACZNIK_15_NIE:
            return False
    raise BladFormularzaFakturyError(
        "załącznik 15",
        f"znacznik załącznika nr 15 musi być „tak” albo „nie” (także 1, 0, true, false), otrzymano {wartosc!r}.",
        pozycja=pozycja,)


_TOWAR_ZAL15 = {"towar": True, "usluga": False, "usługa": False}


def _towar_zal15(wartosc: str | None, *, zalacznik: bool, pozycja: int) -> bool | None:
    """Rodzaj pozycji z załącznika nr 15: `True` towar, `False` usługa, `None` nie podano.
    Rodzaj bez załącznika to odmowa: pozycja spoza załącznika nie ma czego rozstrzygać."""
    if wartosc is None or not wartosc.strip():
        return None
    znormalizowany = wartosc.strip().lower()
    if znormalizowany not in _TOWAR_ZAL15:
        raise BladFormularzaFakturyError(
            "towar/usługa",
            f"rodzaj pozycji z załącznika nr 15 musi być „towar” albo „usługa”, otrzymano {wartosc!r}.",
            pozycja=pozycja,
        )
    if not zalacznik:
        raise BladFormularzaFakturyError(
            "towar/usługa",
            "rodzaj towar/usługa podaje się tylko dla pozycji z załącznikiem nr 15.",
            pozycja=pozycja,
        )
    return _TOWAR_ZAL15[znormalizowany]


def _wiersz_pusty(wiersz: WierszPozycji) -> bool:
    """Wiersz formularza, którego nikt nie ruszył: bez nazwy i bez ceny
    (puste albo zero). Ilość i jednostka mają wartości startowe, stawki VAT
    nie ma (program jej nie zgaduje), więc o pustości nie rozstrzygają. Oznaczenie OSS też nie: wiersz z rodzajem
    sprzedaży bez nazwy i ceny to odmowa, a nie pominięcie."""
    if wiersz.nazwa.strip():
        return False
    pola_oss = (wiersz.oss_rodzaj, wiersz.oss_stawka_panstwa, wiersz.oss_zrodlo_stawki)
    if any(_napis_lub_brak(pole) is not None for pole in pola_oss):
        return False
    cena = wiersz.cena_netto.strip()
    if not cena:
        return True
    try:
        return parsuj_kwote(cena) == 0
    except NieprawidloweDaneError:
        return False


def _oss_pozycji(wiersz: WierszPozycji, *, pozycja: int) -> OssPozycja | None:
    """Oznaczenie OSS z trzech pól wiersza. Brak wszystkich to pozycja poza OSS (`None`).
    Stawka albo źródło bez rodzaju to odmowa, nie zgadywanie rodzaju. Stawka i źródło odmawiają pod własnym
    polem, żeby wiersz poleceń wskazał właściwy klucz, a nie `oss-rodzaj`."""
    rodzaj = _napis_lub_brak(wiersz.oss_rodzaj)
    stawka = _napis_lub_brak(wiersz.oss_stawka_panstwa)
    zrodlo = _napis_lub_brak(wiersz.oss_zrodlo_stawki)
    if rodzaj is None:
        if stawka is not None or zrodlo is not None:
            raise BladFormularzaFakturyError(
                "oss", "stawka państwa albo źródło bez rodzaju sprzedaży (wsto, tbe, poza_oss, ioss, ioss_akcyza).", pozycja=pozycja
            )
        return None
    stawka_panstwa = None if stawka is None else _liczba("stawka państwa", stawka, pozycja=pozycja)
    if stawka_panstwa is not None and not 0 < stawka_panstwa <= 100:
        # Ta sama granica pilnuje `OssPozycja`, ale tu odmowa idzie pod pole stawki, a nie pod `oss`.
        raise BladFormularzaFakturyError(
            "stawka państwa", "musi być procentem większym od zera i nie większym od 100.", pozycja=pozycja
        )
    zrodlo_stawki = None if zrodlo is None else _tekst("źródło stawki", zrodlo, maks=_MAKS_512, pozycja=pozycja)
    try:
        return OssPozycja(rodzaj=rodzaj, stawka_panstwa=stawka_panstwa, zrodlo=zrodlo_stawki)
    except ValueError as e:
        raise BladFormularzaFakturyError("oss", str(e), pozycja=pozycja) from e


def pozycje_z_wierszy(
    wiersze: Sequence[WierszPozycji], *, pomijaj_puste: bool = False
) -> tuple[PozycjaFaktury, ...]:
    """Wiersze formularza -> pozycje faktury albo odmowa.

    `pomijaj_puste=True` (okno, strona: formularz ma wiersz startowy i
    wiersze dodane na zapas) pomija WYŁĄCZNIE wiersze całkiem nietknięte
    (`_wiersz_pusty`); wiersz z ceną i bez nazwy jest odmową, nie
    pominięciem. Wiersz poleceń (`pomijaj_puste=False`) nie pomija niczego.
    Brak pozycji jest odmową."""
    pozycje: list[PozycjaFaktury] = []
    numer = 0
    for wiersz in wiersze:
        if pomijaj_puste and _wiersz_pusty(wiersz):
            continue
        numer += 1
        nazwa = _tekst("nazwa", wiersz.nazwa, maks=_MAKS_512, pozycja=numer)
        jm = _tekst("jednostka miary", wiersz.jm, maks=_MAKS_256, pozycja=numer)
        ilosc = _liczba("ilość", wiersz.ilosc, pozycja=numer)
        cena = _liczba("cena netto", wiersz.cena_netto, pozycja=numer)
        zalacznik = _zalacznik_15(wiersz.zalacznik_15, pozycja=numer)
        towar = _towar_zal15(wiersz.towar_zal15, zalacznik=zalacznik, pozycja=numer)
        oss = _oss_pozycji(wiersz, pozycja=numer)
        try:
            pozycje.append(
                PozycjaFaktury(
                    nazwa=nazwa,
                    ilosc=ilosc,
                    jm=jm,
                    cena_netto=cena,
                    stawka_vat=wiersz.stawka_vat,
                    zalacznik_15=zalacznik,
                    towar_zal15=towar,
                    oss=oss,
                )
            )
        except ValueError as e:
            raise BladFormularzaFakturyError("pozycja", str(e), pozycja=numer) from e
    if not pozycje:
        raise BladFormularzaFakturyError("pozycje", "Dodaj co najmniej jedną pozycję faktury.")
    return tuple(pozycje)


def _napis_lub_brak(wartosc: str | None) -> str | None:
    if wartosc is None:
        return None
    wynik = wartosc.strip()
    return wynik or None


def _kurs_nbp(
    opis: str,
    waluta: str,
    kurs: str | None,
    tabela: str | None,
    data_publikacji: str | date | None,
) -> KursNbp | None:
    """Kurs NBP z napisów formularza: trzy pola (kurs, numer tabeli, data
    publikacji) albo żadne. Brak któregoś z trzech przy wpisanych pozostałych
    to odmowa — kursu bez tabeli nie da się sprawdzić, a program nie uzupełnia
    go sam (reguła 5)."""
    kurs_t = _napis_lub_brak(kurs)
    tabela_t = _napis_lub_brak(tabela)
    data_t: str | date | None = (
        _napis_lub_brak(data_publikacji) if isinstance(data_publikacji, str) else data_publikacji
    )
    if kurs_t is None and tabela_t is None and data_t is None:
        return None
    if kurs_t is None or tabela_t is None or data_t is None:
        raise BladFormularzaFakturyError(
            f"kurs {opis}",
            "kurs NBP wymaga trzech pól: kursu, numeru tabeli i daty publikacji.")
    try:
        wartosc = parsuj_kwote(kurs_t)
    except NieprawidloweDaneError as e:
        raise BladFormularzaFakturyError(f"kurs {opis}", f"„{kurs_t}” nie jest liczbą.") from e
    data_publikacji_d = _data(f"data publikacji kursu {opis}", data_t)
    try:
        return KursNbp(
            waluta=waluta, kurs=wartosc, tabela=tabela_t, data_publikacji=data_publikacji_d
        )
    except ValueError as e:
        raise BladFormularzaFakturyError(f"kurs {opis}", str(e)) from e


def data_sprzedazy_z_formularza(
    wartosc: str | date | None, data_wystawienia: date, *, okresowa: bool
) -> date:
    """Data sprzedaży z formularza: wpisana data, a pusta to data wystawienia.

    Usługa okresowa (art. 14 ust. 1e PIT) nie ma domyślnej daty: przychód w KPiR powstaje na koniec okresu,
    więc pusta data to odmowa przed numerem. Tę samą regułę mają CLI, okno i strona (`faktury wystaw`)."""
    if isinstance(wartosc, date):
        return wartosc
    if wartosc is None or not wartosc.strip():
        if okresowa:
            raise BladFormularzaFakturyError(
                "data sprzedaży",
                "usługa rozliczana w okresach wymaga jawnej daty sprzedaży (koniec okresu rozliczeniowego); "
                "program nie zgaduje tej daty.")
        return data_wystawienia
    return _data("data sprzedaży", wartosc)


def przygotuj_dane_faktury(
    pola: PolaFaktury,
    pozycje: tuple[PozycjaFaktury, ...],
    *,
    rok_rozpoczecia_dzialalnosci: Callable[[], int],
) -> Callable[[str], DaneFaktury]:
    """Sprawdza nagłówek faktury i zwraca `zbuduj_dane(numer)` w kształcie,
    którego oczekuje `klienci.polecenia.wystaw_fakture`.

    Cała walidacja dzieje się TU, przed rezerwacją numeru: wywołanie
    zwróconej funkcji tylko składa gotowe wartości i nie ma już czym
    odmówić. `DaneFaktury.__post_init__` (stawka a tryb VAT, pusta lista)
    jest uruchamiane próbnie, żeby jego odmowa też wyszła przed rezerwacją."""
    data_wystawienia = _data("data wystawienia", pola.data_wystawienia)
    data_sprzedazy = data_sprzedazy_z_formularza(
        pola.data_sprzedazy, data_wystawienia, okresowa=pola.usluga_okresowa)
    termin: date | None = None
    if isinstance(pola.termin_platnosci, str):
        if pola.termin_platnosci.strip():
            termin = _data("termin płatności", pola.termin_platnosci)
    elif pola.termin_platnosci is not None:
        termin = _data("termin płatności", pola.termin_platnosci)
    okres_od = _data_opcjonalna("początek okresu", pola.okres_od)
    okres_do = _data_opcjonalna("koniec okresu", pola.okres_do)

    miejsce = _tekst("miejsce wystawienia", pola.miejsce_wystawienia, maks=_MAKS_256)
    kod_kraju_nabywcy = _tekst("kod kraju nabywcy", pola.nabywca_kod_kraju, maks=2)
    if not re.fullmatch(r"[A-Z]{2}", kod_kraju_nabywcy):
        raise BladFormularzaFakturyError(
            "kod kraju nabywcy", f"„{kod_kraju_nabywcy}” nie jest dwuliterowym kodem ISO.")
    kurs_vat = _kurs_nbp("VAT", pola.waluta, pola.kurs_vat, pola.tabela_vat, pola.data_publikacji_vat)
    kurs_pit = _kurs_nbp("KPiR", pola.waluta, pola.kurs_pit, pola.tabela_pit, pola.data_publikacji_pit)
    sprzedawca = Podmiot(
        nip=_tekst("NIP sprzedawcy", pola.sprzedawca_nip),
        nazwa=_tekst("nazwa sprzedawcy", pola.sprzedawca_nazwa, maks=_MAKS_512),
        adres_l1=_tekst("adres sprzedawcy, linia 1", pola.sprzedawca_adres_l1, maks=_MAKS_512),
        adres_l2=_tekst("adres sprzedawcy, linia 2", pola.sprzedawca_adres_l2, maks=_MAKS_512),
    )
    if not isinstance(pola.faktura_do_paragonu, bool):
        raise BladFormularzaFakturyError("faktura do paragonu", "podaj tak albo nie.")
    if pola.nabywca_rodzaj_id == "brak_id":
        if (pola.nabywca_nip or "").strip():
            raise BladFormularzaFakturyError(
                "NIP nabywcy",
                "nabywca bez identyfikatora nie ma NIP: wyczyść pole albo wybrać rodzaj „nip”.")
        nabywca_nip = ""
    else:
        nabywca_nip = _tekst("NIP nabywcy", pola.nabywca_nip)
    nabywca_nazwa = _tekst("nazwa nabywcy", pola.nabywca_nazwa, maks=_MAKS_512)
    nabywca_adres_l1 = _tekst("adres nabywcy, linia 1", pola.nabywca_adres_l1, maks=_MAKS_512)
    nabywca_adres_l2 = _tekst("adres nabywcy, linia 2", pola.nabywca_adres_l2, maks=_MAKS_512)
    rodzaj_id = _RODZAJE_IDENTYFIKATORA.get(pola.nabywca_rodzaj_id)
    if rodzaj_id is None:
        raise BladFormularzaFakturyError(
            "rodzaj identyfikatora nabywcy",
            f"musi być jednym z {list(_RODZAJE_IDENTYFIKATORA)}, otrzymano {pola.nabywca_rodzaj_id!r}.")
    try:
        nabywca = Podmiot(
            nip=nabywca_nip,
            nazwa=nabywca_nazwa,
            adres_l1=nabywca_adres_l1,
            adres_l2=nabywca_adres_l2,
            kod_kraju=kod_kraju_nabywcy,
            rodzaj_id=rodzaj_id,
        )
    except ValueError as e:
        raise BladFormularzaFakturyError("nabywca", str(e)) from e
    tryb: TrybVAT
    if pola.tryb_vat == "vat":
        tryb = "vat"
    elif pola.tryb_vat == "zwolniony_113":
        tryb = "zwolniony_113"
    else:
        raise BladFormularzaFakturyError(
            "tryb VAT", f"musi być jednym z {list(_TRYBY_VAT)}, otrzymano {pola.tryb_vat!r}.")

    stawki = {p.stawka_vat for p in pozycje}
    try:
        sprawdz_fakture_do_paragonu(pola.faktura_do_paragonu, tryb, stawki)
    except ValueError as e:
        raise BladFormularzaFakturyError("faktura do paragonu", str(e)) from e
    rozlicza = _tak_nie("nabywca rozlicza podatek", pola.nabywca_rozlicza_podatek)
    if "np I" in stawki and rozlicza is None:
        raise BladFormularzaFakturyError(
            "nabywca rozlicza podatek",
            "faktura z np I wymaga wskazania „tak” albo „nie”: czy nabywca rozlicza podatek "
            "(odwrotne obciążenie, art. 106e ust. 1 pkt 18 ustawy o VAT).")
    if "np I" not in stawki and rozlicza is not None:
        raise BladFormularzaFakturyError(
            "nabywca rozlicza podatek", "pole dotyczy wyłącznie faktury z np I.")
    posrednik = _tak_nie("pośrednik w procedurze trójstronnej", pola.vat_ue_posrednik)
    if "0 WDT" in stawki and posrednik is None:
        raise BladFormularzaFakturyError(
            "pośrednik w procedurze trójstronnej",
            "faktura WDT wymaga wskazania „tak” albo „nie”: czy wystawiający jest pośrednikiem "
            "w uproszczonej procedurze trójstronnej (art. 135 ust. 1 pkt 4 ustawy o VAT).")
    if "0 WDT" not in stawki and posrednik is not None:
        raise BladFormularzaFakturyError(
            "pośrednik w procedurze trójstronnej", "pole dotyczy wyłącznie faktury WDT.")
    jst, podmioty_jst = _znacznik_podmiotu(
        "JST", pola.jst, pola.jst_nip, pola.jst_nazwa, ROLA_PODMIOT3_JST, "jednostki podrzędnej JST")
    gv, podmioty_gv = _znacznik_podmiotu(
        "GV", pola.gv, pola.gv_nip, pola.gv_nazwa, ROLA_PODMIOT3_GV, "członka grupy VAT")
    podmiot3 = podmioty_jst + podmioty_gv
    if gv and any(p.nip == nabywca_nip for p in podmioty_gv):
        # Odmowa przed rezerwacją numeru, ta sama reguła co w `DaneFaktury` (przy GV nabywcą jest grupa VAT).
        raise BladFormularzaFakturyError(
            "podmiot trzeci (GV)",
            "przy GV nabywcą jest grupa VAT, a członek idzie do Podmiot3 z rolą 10: NIP członka nie może być "
            "NIP nabywcy.")
    ostatni = _napis_lub_brak(pola.vat_ue_ostatni)
    kraj_sme = _napis_lub_brak(pola.zwolnienie_sme_kraj)
    if kraj_sme is not None:
        kraj_sme = kraj_sme.upper()
        if tryb != "zwolniony_113":
            raise BladFormularzaFakturyError(
                "zwolnienie SME", "wymaga trybu zwolnienia z art. 113 (tryb „zwolniony_113”).")

    def zbuduj_dane(numer: str) -> DaneFaktury:
        return DaneFaktury(
            numer=numer,
            data_wystawienia=data_wystawienia,
            data_sprzedazy=data_sprzedazy,
            miejsce_wystawienia=miejsce,
            sprzedawca=sprzedawca,
            nabywca=nabywca,
            faktura_do_paragonu=pola.faktura_do_paragonu,
            tryb_vat=tryb,
            zwolnienie_sme_kraj=kraj_sme,
            usluga_budowlana=bool(pola.usluga_budowlana),
            usluga_art19a_5pkt4=bool(pola.usluga_art19a_5pkt4),
            usluga_okresowa=bool(pola.usluga_okresowa),
            dostawa_srodka_trwalego=pola.dostawa_srodka_trwalego,
            usluga_art19a_ust3_4=bool(pola.usluga_art19a_ust3_4),
            okres_od=okres_od,
            okres_do=okres_do,
            potwierdzenie_wywozu=bool(pola.potwierdzenie_wywozu),
            pozycje=pozycje,
            termin_platnosci=termin,
            waluta=pola.waluta,
            kurs=kurs_vat,
            kurs_pit=kurs_pit,
            nabywca_rozlicza_podatek=rozlicza,
            jst=jst,
            gv=gv,
            podmiot3=podmiot3,
            vat_ue_posrednik=bool(posrednik),
            vat_ue_ostatni=ostatni,
            # Art. 113 ust. 9 dotyczy roku, w którym podatnik zaczął wykonywać czynności.
            # Rok startu czyta się dopiero przy zwolnieniu: tylko art. 113 ust. 9 go potrzebuje, a faktura
            # bez zwolnienia nie musi wymagać daty rozpoczęcia w configu.
            zwolnienie_ust_9=tryb == "zwolniony_113" and data_sprzedazy.year == rok_rozpoczecia_dzialalnosci(),
        )

    try:
        zbuduj_dane("PROBA")
    except ValueError as e:
        raise BladFormularzaFakturyError("faktura", str(e)) from e
    return zbuduj_dane


#: Pola nagłówka faktury, które strona i kolejka przekazują jako napisy
#: (`pola` w `wystaw_fakture_z_formularza`). NIP i nazwa sprzedawcy idą z
#: konfiguracji, NIP nabywcy i termin płatności z osobnych argumentów.
_POLA_NAGLOWKA_FAKTURY = frozenset(
    {
        "jst",
        "gv",
        "data_wystawienia",
        "data_sprzedazy",
        "miejsce_wystawienia",
        "sprzedawca_adres_l1",
        "sprzedawca_adres_l2",
        "nabywca_nazwa",
        "nabywca_adres_l1",
        "nabywca_adres_l2",
        "tryb_vat",
        "usluga_budowlana",
    }
)
#: Pola walutowe (faktura w walucie obcej, art. 31a VAT i art. 11a PIT). Brak
#: wpisu znaczy fakturę krajową w PLN, nabywcę z Polski z NIP — to jest jedyna
#: wartość domyślna tej warstwy, a kurs bez wszystkich trzech pól jest odmową.
_POLA_WALUTOWE_FAKTURY = frozenset(
    {
        "waluta",
        "nabywca_kod_kraju",
        "nabywca_rodzaj_id",
        "kurs_vat",
        "tabela_vat",
        "data_publikacji_vat",
        "kurs_pit",
        "tabela_pit",
        "data_publikacji_pit",
        "nabywca_rozlicza_podatek",
        "vat_ue_posrednik",
        "vat_ue_ostatni",
    }
)
#: Pola opcjonalne: brak wpisu albo pusty napis znaczy zwykłą fakturę (bez oznaczenia FP, bez zwolnienia SME).
#: Zwolnienie SME nie ma wartości domyślnej: państwo wpisuje człowiek, a program go nie zgaduje.
_POLA_OPCJONALNE_FAKTURY = frozenset(
    {
        "faktura_do_paragonu",
        "dostawa_srodka_trwalego",
        "zwolnienie_sme_kraj",
        "usluga_art19a_5pkt4",
        "usluga_art19a_ust3_4",
        "usluga_okresowa",
        "potwierdzenie_wywozu",
        "okres_od",
        "okres_do",
        "jst_nip",
        "jst_nazwa",
        "gv_nip",
        "gv_nazwa",
    }
)
_POLA_POZYCJI_FAKTURY = frozenset(
    {
        "nazwa",
        "ilosc",
        "jm",
        "cena_netto",
        "stawka_vat",
        "zalacznik_15",
        "towar_zal15",
        "oss_rodzaj",
        "oss_stawka_panstwa",
        "oss_zrodlo_stawki",
    }
)


def wiersze_pozycji_z_formularza(
    pozycje: list[dict[str, Any]],
) -> list[WierszPozycji]:
    wiersze = []
    for numer, wiersz in enumerate(pozycje, start=1):
        obce = sorted(set(wiersz) - _POLA_POZYCJI_FAKTURY)
        if obce:
            raise BladFormularzaFakturyError(
                "pozycja", f"nieznane pola: {', '.join(obce)}.", pozycja=numer
            )
        wiersze.append(
            WierszPozycji(
                nazwa=str(wiersz.get("nazwa", "")),
                ilosc=str(wiersz.get("ilosc", "")),
                jm=str(wiersz.get("jm", "")),
                cena_netto=str(wiersz.get("cena_netto", "")),
                stawka_vat=str(wiersz.get("stawka_vat", "")),
                zalacznik_15=wiersz.get("zalacznik_15"),
                towar_zal15=napis_opcjonalny(wiersz.get("towar_zal15")),
                oss_rodzaj=napis_opcjonalny(wiersz.get("oss_rodzaj")),
                oss_stawka_panstwa=napis_opcjonalny(wiersz.get("oss_stawka_panstwa")),
                oss_zrodlo_stawki=napis_opcjonalny(wiersz.get("oss_zrodlo_stawki")),
            )
        )
    return wiersze


def wartosc_logiczna(pole: str, wartosc: object) -> bool:
    """Tylko wartość logiczna: `bool("nie")` dałoby „tak” i późniejszy termin wystawienia faktury albo VAT."""
    if not isinstance(wartosc, bool):
        raise BladFormularzaFakturyError(pole, f"oczekiwano tak albo nie, otrzymano {wartosc!r}.")
    return wartosc


def odpowiedz_tak_nie(pole: str, wartosc: object) -> bool | None:
    """Odpowiedź „tak”/„nie” z formularza. Brak albo pusty napis to brak odpowiedzi (`None`), a nie „nie”: program
    nie zgaduje dostawy własnego środka trwałego."""
    if wartosc is None or wartosc == "":
        return None
    if isinstance(wartosc, bool):
        return wartosc
    if wartosc in ("tak", "nie"):
        return wartosc == "tak"
    raise BladFormularzaFakturyError(pole, f"oczekiwano tak, nie albo braku odpowiedzi, otrzymano {wartosc!r}.")


def przygotuj_dane_z_formularza(
    cfg: Konfiguracja,
    *,
    nabywca_nip: str,
    pola: dict[str, Any],
    pozycje: list[dict[str, Any]],
    termin: date | None,
) -> tuple[Callable[[str], DaneFaktury], tuple[PozycjaFaktury, ...]]:
    """Napisy formularza (okno, strona, kolejka) -> `zbuduj_dane(numer)` i
    pozycje.

    Cała konwersja i walidacja stoi w `klienci.formularze_faktury`;
    ten adapter tylko układa jej argumenty. Nieznane albo
    brakujące pole to odmowa (`BladFormularzaFakturyError`), nie wartość
    domyślna (reguła 5)."""
    nieznane = sorted(set(pola) - _POLA_NAGLOWKA_FAKTURY - _POLA_WALUTOWE_FAKTURY - _POLA_OPCJONALNE_FAKTURY)
    if nieznane:
        raise BladFormularzaFakturyError(
            "faktura", f"nieznane pola nagłówka: {', '.join(nieznane)}."
        )
    # Waluta, kod kraju i rodzaj identyfikatora nabywcy są wymagane jawnie: brak to
    # odmowa, a nie faktura krajowa w PLN (reguła 5). Kursy są opcjonalne (patrz niżej).
    wymagane = (_POLA_NAGLOWKA_FAKTURY | {"waluta", "nabywca_kod_kraju", "nabywca_rodzaj_id"}) - {"usluga_budowlana"}
    brak = sorted(pole for pole in wymagane if pole not in pola)
    if brak:
        if {"jst", "gv"} & set(brak):
            # Szablon cykliczny i inne źródła bez formularza nie zapisują tych odpowiedzi (bez migracji),
            # więc odmowa mówi, co zrobić, zamiast ogólnej listy pól.
            raise BladFormularzaFakturyError(
                "znaczniki JST i GV",
                "brak odpowiedzi „tak” albo „nie” na pytanie o jednostkę JST i członka grupy VAT. Program tego "
                "nie zgaduje: wskaż je w formularzu faktury.",
            )
        raise BladFormularzaFakturyError(
            "faktura", f"brakuje pól nagłówka: {', '.join(brak)}."
        )
    pozycje_faktury = pozycje_z_wierszy(
        wiersze_pozycji_z_formularza(pozycje), pomijaj_puste=True
    )
    sprzedawca_nip, sprzedawca_nazwa = sprzedawca_z_konfiguracji(cfg)
    zbuduj_dane = przygotuj_dane_faktury(
        PolaFaktury(
            data_wystawienia=str(pola["data_wystawienia"]),
            data_sprzedazy=str(pola["data_sprzedazy"]),
            miejsce_wystawienia=str(pola["miejsce_wystawienia"]),
            sprzedawca_nip=sprzedawca_nip,
            sprzedawca_nazwa=sprzedawca_nazwa,
            sprzedawca_adres_l1=str(pola["sprzedawca_adres_l1"]),
            sprzedawca_adres_l2=str(pola["sprzedawca_adres_l2"]),
            nabywca_nip=nabywca_nip,
            nabywca_nazwa=str(pola["nabywca_nazwa"]),
            nabywca_adres_l1=str(pola["nabywca_adres_l1"]),
            nabywca_adres_l2=str(pola["nabywca_adres_l2"]),
            tryb_vat=str(pola["tryb_vat"]),
            usluga_budowlana=wartosc_logiczna("usluga_budowlana", pola.get("usluga_budowlana", False)),
            usluga_art19a_5pkt4=wartosc_logiczna("usluga_art19a_5pkt4", pola.get("usluga_art19a_5pkt4", False)),
            potwierdzenie_wywozu=wartosc_logiczna("potwierdzenie_wywozu", pola.get("potwierdzenie_wywozu", False)),
            usluga_art19a_ust3_4=wartosc_logiczna("usluga_art19a_ust3_4", pola.get("usluga_art19a_ust3_4", False)),
            usluga_okresowa=wartosc_logiczna("usluga_okresowa", pola.get("usluga_okresowa", False)),
            dostawa_srodka_trwalego=odpowiedz_tak_nie("dostawa_srodka_trwalego", pola.get("dostawa_srodka_trwalego")),
            okres_od=pola.get("okres_od") or None,
            okres_do=pola.get("okres_do") or None,
            termin_platnosci=termin,
            waluta=str(pola["waluta"]),
            nabywca_kod_kraju=str(pola["nabywca_kod_kraju"]),
            nabywca_rodzaj_id=str(pola["nabywca_rodzaj_id"]),
            kurs_vat=napis_opcjonalny(pola.get("kurs_vat")),
            tabela_vat=napis_opcjonalny(pola.get("tabela_vat")),
            data_publikacji_vat=napis_opcjonalny(pola.get("data_publikacji_vat")),
            kurs_pit=napis_opcjonalny(pola.get("kurs_pit")),
            tabela_pit=napis_opcjonalny(pola.get("tabela_pit")),
            data_publikacji_pit=napis_opcjonalny(pola.get("data_publikacji_pit")),
            nabywca_rozlicza_podatek=pola.get("nabywca_rozlicza_podatek"),
            vat_ue_posrednik=pola.get("vat_ue_posrednik"),
            vat_ue_ostatni=napis_opcjonalny(pola.get("vat_ue_ostatni")),
            jst=pola.get("jst"),
            jst_nip=napis_opcjonalny(pola.get("jst_nip")),
            jst_nazwa=napis_opcjonalny(pola.get("jst_nazwa")),
            gv=pola.get("gv"),
            gv_nip=napis_opcjonalny(pola.get("gv_nip")),
            gv_nazwa=napis_opcjonalny(pola.get("gv_nazwa")),
            faktura_do_paragonu=pola.get("faktura_do_paragonu", False),
            zwolnienie_sme_kraj=napis_opcjonalny(pola.get("zwolnienie_sme_kraj")),
        ),
        pozycje_faktury,
        rok_rozpoczecia_dzialalnosci=lambda: cfg.data_rozpoczecia.year,
    )
    return zbuduj_dane, pozycje_faktury


def napis_opcjonalny(wartosc: Any) -> str | None:
    """Pole opcjonalne z napisów: `None` albo napis (liczby z JSON-u też
    przechodzą przez `str`, a odczyt kwoty robi `formularze_faktury`)."""
    return None if wartosc is None else str(wartosc)


def data_terminu(napis: str) -> date | None:
    """Termin płatności z napisu formularza: pusty znaczy brak terminu, zły format to odmowa."""
    if not napis.strip():
        return None
    try:
        return date.fromisoformat(napis.strip())
    except ValueError as blad:
        raise BladFormularzaFakturyError("termin", "termin płatności ma postać RRRR-MM-DD.") from blad


@dataclass(frozen=True)
class PodsumowanieFaktury:
    """Ekran potwierdzenia wysyłki: sumy per stawka i łącznie, P_18A i
    (gdy dotyczy) ostrzeżenie art. 9a ust. 3 ustawy o PIT. Czysty odczyt."""

    #: `(stawka, netto, vat, brutto)` dla stawek użytych na fakturze, w
    #: porządku napisów stawek.
    per_stawka: tuple[tuple[str, Decimal, Decimal, Decimal], ...]
    netto: Decimal
    vat: Decimal
    brutto: Decimal
    mpp_obowiazkowy_opis: str
    #: Treść ostrzeżenia art. 9a (kod `podatki.ryzyko_utraty_liniowego`) albo `None`, gdy nabywca nie jest
    #: na liście pracodawców. To samo sprawdzenie robi wystawienie.
    ostrzezenie_9a: str | None
    #: Odmowa przesunięcia progu OSS (art. 22a ust. 2), która wymaga potwierdzenia przed wystawieniem.
    ostrzezenie_oss: str | None
    #: Podatek państwa konsumenta (OSS, IOSS), zawarty w `brutto`.
    vat_panstwa: Decimal
    #: Równowartość w złotych po kursie VAT (gdy waluta nie jest PLN), liczona jak w rejestrze VAT.
    netto_pln: Decimal | None = None
    vat_pln: Decimal | None = None
    brutto_pln: Decimal | None = None


def ostrzezenie_9a(cfg: Konfiguracja, nabywca_nip: str) -> str | None:
    """Ostrzeżenie art. 9a dla nabywcy z listy pracodawców, `None` gdy go tam
    nie ma. Jedyny kod `core.stop_9a` to to ostrzeżenie. Okno i strona pokazują
    je przed zatwierdzeniem, a odmowę wystawienia robi adapter przed numerem."""
    try:
        stop_9a_sprawdz(nabywca_nip, cfg.nip_pracodawcow)
    except PodatkiError as e:
        if e.kod != "podatki.ryzyko_utraty_liniowego":
            raise
        return str(e)
    return None


@dataclass(frozen=True)
class StanFormularza:
    """Stan formularza faktury dla okna, strony i CLI: co pokazać, co odmawia, sumy i ostrzeżenia. Czysty odczyt.

    Sumy są napisami gotowymi do pokazania. `None` w `sumy` znaczy, że formularz nie przechodzi walidacji,
    więc nie ma czego sumować."""

    #: Pola zależne od trybu VAT i usług. Reszta formularza jest zawsze widoczna.
    widoczne: tuple[str, ...]
    #: `(pole, komunikat)` pierwszej odmowy; pusta krotka, gdy formularz da się wystawić.
    bledy: tuple[tuple[str, str], ...]
    #: `(netto, VAT, brutto)` napisami; `None`, gdy formularz ma błędy.
    sumy: tuple[str, str, str] | None
    mpp_tekst: str | None
    #: Ostrzeżenie art. 9a dla nabywcy z listy pracodawców, `None` gdy go tam nie ma.
    blok_9a: str | None
    #: Ostrzeżenie o przesunięciu progu OSS, `None` gdy go nie ma.
    ostrzezenie_oss: str | None
    #: `(rodzaj kursu, dzień tabeli NBP)` dla waluty obcej, której kurs nie jest jeszcze wpisany.
    potrzebny_kurs: tuple[str, str] | None


def policz_podsumowanie(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    nabywca_nip: str,
    pola: dict[str, Any],
    zbuduj_dane: Callable[[str], DaneFaktury],
    pozycje_faktury: tuple[PozycjaFaktury, ...],
) -> PodsumowanieFaktury:
    """Sumy, MPP, art. 9a i próg OSS z jednego formularza. Podgląd przed wysyłką i stan formularza
    wołają tę funkcję, więc pokazują to samo."""
    # Faktura SME odmawia już tutaj, przed kolejką: podgląd idzie tą samą drogą co wystawienie.
    # Numer jeszcze nie istnieje, więc w komunikacie stoi jego opis zamiast numeru. Zwykłe faktury
    # zostają bez zmian: ich odmowy zwolnienia z art. 113 działają jak dotychczas, przy wystawieniu.
    if pola.get("zwolnienie_sme_kraj"):
        zbuduj_z_limitem, _ostrzezenia = uslugi_zwolnienie_vat.z_ostrzezeniami_limitu(cfg, conn, zbuduj_dane)
        zbuduj_z_limitem("(przed numeracją)")
    waluta = str(pola.get("waluta") or "PLN").strip().upper()
    dane_podgladu = zbuduj_dane("(przed numeracją)")
    dane_waluty = None if waluta == "PLN" else dane_podgladu
    kurs = None if dane_waluty is None else dane_waluty.kurs
    sumy = podsumuj_pozycje(
        pozycje_faktury,
        dane_podgladu.data_sprzedazy,
        nabywca_podatnik=dane_podgladu.nabywca.czy_podatnik,
        kurs=None if kurs is None else kurs.kurs,
    )
    return PodsumowanieFaktury(
        per_stawka=tuple(
            (stawka, netto, vat, brutto)
            for stawka, (netto, vat, brutto) in sorted(sumy.per_stawka.items())
        ),
        netto=sumy.netto,
        vat=sumy.vat,
        brutto=sumy.brutto,
        mpp_obowiazkowy_opis=sumy.mpp_obowiazkowy_opis,
        ostrzezenie_9a=ostrzezenie_9a(cfg, nabywca_nip),
        ostrzezenie_oss=oss_sprzedaz.ostrzezenie_progu(conn, dane_podgladu),
        vat_panstwa=sumy.vat_panstwa,
        netto_pln=None if dane_waluty is None else dane_waluty.netto_pln,
        vat_pln=None if dane_waluty is None else dane_waluty.vat_pln,
        brutto_pln=None if dane_waluty is None else dane_waluty.brutto_pln,
    )


def stan_formularza(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    nabywca_nip: str,
    pola: dict[str, Any],
    pozycje: list[dict[str, Any]],
) -> StanFormularza:
    """Stan formularza faktury: odmowy przy polach, sumy i ostrzeżenia tak, jak dałby je zapis.

    Termin płatności idzie z pola `termin_platnosci` (napis RRRR-MM-DD, pusty znaczy brak terminu). Zapis bez
    odpowiedzi JST albo GV odmawia, więc stan pokazuje to jako błąd, a sumy zostają `None`. Odmowa domenowa
    i błąd wartości wracają jako wpis w `bledy`, a nie jako wyjątek: formularz pokazuje je przy polu."""
    widoczne = _widoczne(pola)
    pola_bez_terminu = {k: v for k, v in pola.items() if k != "termin_platnosci"}
    try:
        termin = data_terminu(str(pola.get("termin_platnosci") or ""))
        zbuduj_dane, pozycje_faktury = przygotuj_dane_z_formularza(
            cfg,
            nabywca_nip=nabywca_nip,
            pola=pola_bez_terminu,
            pozycje=pozycje,
            termin=termin,
        )
        podsumowanie = policz_podsumowanie(
            cfg,
            conn,
            nabywca_nip=nabywca_nip,
            pola=pola_bez_terminu,
            zbuduj_dane=zbuduj_dane,
            pozycje_faktury=pozycje_faktury,
        )
    except (BladProgramuError, ValueError) as blad:
        return StanFormularza(
            widoczne=widoczne,
            bledy=(_odmowa(blad),),
            sumy=None,
            mpp_tekst=None,
            blok_9a=ostrzezenie_9a(cfg, nabywca_nip),
            ostrzezenie_oss=None,
            potrzebny_kurs=_potrzebny_kurs(pola, pozycje),
        )
    return StanFormularza(
        widoczne=widoczne,
        bledy=(),
        sumy=(
            formatuj_kwote(podsumowanie.netto),
            formatuj_kwote(podsumowanie.vat),
            formatuj_kwote(podsumowanie.brutto),
        ),
        mpp_tekst=podsumowanie.mpp_obowiazkowy_opis,
        blok_9a=podsumowanie.ostrzezenie_9a,
        ostrzezenie_oss=podsumowanie.ostrzezenie_oss,
        potrzebny_kurs=None,
    )


def _odmowa(blad: Exception) -> tuple[str, str]:
    """Pole i komunikat odmowy dla formularza. Odmowa bez pola nazwanego przez program wskazuje „faktura”."""
    if isinstance(blad, BladFormularzaFakturyError):
        pole = blad.pole if blad.pozycja is None else f"{blad.pole} (pozycja {blad.pozycja})"
        return pole, blad.komunikat
    return "faktura", str(blad)


def _widoczne(pola: dict[str, Any]) -> tuple[str, ...]:
    """Pola zależne od trybu VAT i usług. Zwolniony pokazuje podstawę zwolnienia, a nie stawkę pozycji.
    Termin płatności jest widoczny zawsze. Okres idzie tylko przy usługach z art. 19a ust. 5 pkt 4 albo ust. 3 i 4,
    a nie przy usłudze okresowej z art. 14 ust. 1e PIT, która okresu nie przyjmuje."""
    widoczne: list[str] = ["zwolnienie_sme_kraj"] if pola.get("tryb_vat") == "zwolniony_113" else ["stawka_vat"]
    widoczne.append("termin_platnosci")
    if pola.get("usluga_art19a_5pkt4") is True or pola.get("usluga_art19a_ust3_4") is True:
        widoczne.extend(("okres_od", "okres_do"))
    return tuple(widoczne)


def _potrzebny_kurs(pola: dict[str, Any], pozycje: list[dict[str, Any]]) -> tuple[str, str] | None:
    """Kurs NBP, którego brakuje przy walucie obcej: rodzaj i dzień powstania kursu, który przyjmuje
    `kurs_nbp_pobierz`. Ten dzień nie jest dniem tabeli: pobieranie cofa się o dzień roboczy samo.
    Przy PLN, przy niepełnych danych i przy usłudze z art. 19a ust. 5 pkt 4 bez terminu nie ma czego pytać."""
    if str(pola.get("waluta") or "PLN").strip().upper() == "PLN":
        return None
    try:
        data_wystawienia = date.fromisoformat(str(pola["data_wystawienia"]))
        sprzedaz_tekst = str(pola.get("data_sprzedazy") or "").strip()
        data_sprzedazy = date.fromisoformat(sprzedaz_tekst) if sprzedaz_tekst else data_wystawienia
        termin = data_terminu(str(pola.get("termin_platnosci") or ""))
    except (KeyError, ValueError, BladFormularzaFakturyError):
        return None
    art19a_5pkt4 = pola.get("usluga_art19a_5pkt4") is True
    if art19a_5pkt4 and termin is None:
        # Dzień powstania obowiązku zależy od terminu płatności, którego nie ma, więc nie ma czego podać.
        return None
    if not (pola.get("kurs_vat") and pola.get("tabela_vat") and pola.get("data_publikacji_vat")):
        wdt = any(str(p.get("stawka_vat", "")).endswith("WDT") for p in pozycje)
        dzien = dzien_powstania_kursu_vat(
            data_sprzedazy,
            data_wystawienia,
            usluga_budowlana=pola.get("usluga_budowlana") is True,
            nabywca_rodzaj_id=str(pola.get("nabywca_rodzaj_id") or ""),
            wdt=wdt,
            usluga_art19a_5pkt4=art19a_5pkt4,
            termin_platnosci=termin,
        )
        return ("VAT", dzien.isoformat())
    if not (pola.get("kurs_pit") and pola.get("tabela_pit") and pola.get("data_publikacji_pit")):
        dzien = dzien_powstania_kursu_pit(
            data_sprzedazy, data_wystawienia, okresowa=pola.get("usluga_okresowa") is True
        )
        return ("PIT", dzien.isoformat())
    return None
