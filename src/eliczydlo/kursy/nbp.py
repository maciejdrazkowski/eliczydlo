"""Kursy średnie NBP z api.nbp.pl (`kursy/nbp.py`).

Pobieranie działa WYŁĄCZNIE na polecenie użytkownika: funkcję woła
wiersz poleceń (`kurs nbp`), przycisk w formularzu importu usług albo
zlecenie kolejki ze strony — nigdy żaden zegar ani tło. Program nie ma
prawa sam wpisać pobranej wartości do żadnego dokumentu: wynik to
PROPOZYCJA do zatwierdzenia, człowiek przepisuje kurs i numer tabeli do
formularza (`faktura_zakupu.kurs_nbp`, `tabela_nbp`), a księguje dopiero
zwykła droga `uslugi.zakupy_zagraniczne`.
Wyjątki: odbiór faktury z KSeF (`ksef.pull`) zapisuje kurs z art. 11a ust. 2 PIT
razem z fakturą, a dekret zakupu w walucie obcej zapisuje kurs NBP dla dnia operacji
przy dekrecie (`uslugi.ksiegi_dokumenty`). Dzień kursu wynika w nich z daty na
dokumencie albo z operacji, a nie z wyboru człowieka. Kolejny wyjątek to
`kurs uzupelnij --z-nbp`: uzupełnia kurs faktury, którego odbiór nie dostał (NBP nie
odpowiedział); samo polecenie jest zatwierdzeniem. Pozostałe wejścia idą wyłącznie
drogą wymienioną wyżej.

Podstawa reguły dnia: art. 31a ustawy o VAT — przelicza się według
średniego kursu NBP z ostatniego dnia roboczego poprzedzającego dzień
powstania obowiązku podatkowego (ust. 1), a przy fakturze wystawionej
przed powstaniem obowiązku — poprzedzającego dzień jej wystawienia
(ust. 2). Program bierze kurs z tabeli A ogłoszonej w ostatnim dniu
roboczym poprzedzającym DZIEŃ PODANY PRZEZ UŻYTKOWNIKA (w oknie i na
stronie: data wystawienia z formularza; w CLI bez `--data`: dziś, o
czym mówi help i komunikat wyniku); sam go NIE ZGADUJE — data jest
argumentem. To właściwy dzień, gdy podany dzień jest dniem obowiązku
obowiązku podatkowego (importu usług: wcześniejsza z dat wykonania usługi
i zapłaty, art. 19a ust. 1 i 8) albo gdy faktura przyszła przed obowiązkiem
(ust. 2). Kurs kosztu PIT bierze się z dnia wystawienia, więc formularz
wysyła dwa dni i dwa kursy.
NBP nie ogłasza tabel w weekendy i święta, więc gdy podany dzień
poprzedzający nie miał publikacji, szukanie schodzi wstecz dzień po
dniu do najbliższej ogłoszonej tabeli, w granicy `MAX_DNI_WSTECZ`.
Dalsze schodzenie oznaczałoby kurs z dnia, który nie jest ostatnim
dniem roboczym przed zdarzeniem — odmowa zamiast zgadywania.

API jest otwarte, bez uwierzytelnienia i bez sekretów (zweryfikowane
realnym zapytaniem — patrz testy z markerem `siec_test`). Jak
`kontrahenci.bialalista`: błąd sieci albo brak odpowiedzi NIE rzuca
wyjątku — wynik wraca z polem `blad`, a odmowę wyświetla wołający.
Wyjątek (`NieprawidloweDaneError`) należy wyłącznie do złego WEJŚCIA
użytkownika (kod waluty, data z przyszłości), zanim cokolwiek pójdzie
do sieci.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal

import httpx

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.terminarz.swieta import swieta_ustawowe

_BASE_URL = "https://api.nbp.pl/api/exchangerates/tables/A"
_HTTP_TIMEOUT_S = 15.0

#: Trzyliterowy kod waluty ISO 4217 (ten sam kształt co
#: `rejestr_vat.import_uslug._KOD_WALUTY`).
_KOD_WALUTY = re.compile(r"[A-Z]{3}")

#: Granica schodzenia wstecz od dnia poprzedzającego. Publikacje tabeli A
#: stoją w każdy dzień roboczy, więc w praktyce wystarczą 1-4 kroki
#: (weekend, święta z mostkami); dalsze kroki to awaria albo zła data —
#: odmowa zamiast kursu z odległego dnia.
MAX_DNI_WSTECZ = 20


@dataclass(frozen=True)
class WynikKursu:
    """Propozycja kursu do zatwierdzenia. `blad` (siec, brak tabeli,
    waluty nie ma w tabeli) wyklucza `kurs`, `tabela` i `data_publikacji`
    — trzeciego stanu nie da się pomylić z odpowiedzią: pierwsza wymaga
    ponowienia, druga wpisywania kursu z tab NBP przez człowieka."""

    waluta: str
    #: Dzień, dla którego szukano kursu (ostatni dzień roboczy PRZED nim
    #: decyduje o tabeli).
    na_dzien: date
    kurs: Decimal | None = None
    tabela: str | None = None
    data_publikacji: date | None = None
    blad: str | None = None

    @property
    def kurs_do_wpisania(self) -> str | None:
        """Kurs jako napis przepisywany do formularza i `--kurs`:
        przecinek jako separator dziesiętny, bez zaokrąglania — NBP
        ogłasza dokładnie cztery miejsca, `core.kwoty.parsuj_kwote`
        czyta przecinek."""
        if self.kurs is None:
            return None
        return str(self.kurs).replace(".", ",")

    @property
    def komunikat(self) -> str:
        """Gotowe zdanie dla człowieka: CLI je wypisuje, okno pokazuje
        jako etykietę, strona dostaje je w podsumowaniu zadania."""
        if self.blad is not None:
            return (
                f"NIE POBRANO kursu {self.waluta} na dzień {self.na_dzien.isoformat()}: "
                f"{self.blad} Nic nie zostało wpisane; ponów, gdy NBP odpowie, "
                "albo wpisz kurs i numer tabeli z tab NBP ręcznie."
            )
        # Niewariant danych przy braku `blad` to niezmiennik tej klasy:
        # kurs, tabela i data wracają zawsze razem (patrz `pobierz`).
        assert self.kurs is not None
        assert self.tabela is not None
        assert self.data_publikacji is not None
        return (
            f"Kurs średni NBP dla {self.waluta}: {self.kurs_do_wpisania} "
            f"(tabela {self.tabela} z dnia {self.data_publikacji.isoformat()}, "
            f"dla zdarzenia z dnia {self.na_dzien.isoformat()}). "
            "To propozycja do zatwierdzenia: sprawdź wartość i zapisz kurs z numerem "
            "tabeli zwykłą drogą formularza — program sam nie wpisuje kursu do dokumentów."
        )


def _dzis() -> date:
    """Dzień dzisiejszy. Osobny punkt wejścia, żeby testy przesuwały granicę
    „z przyszłości” bez zmiany zegara systemowego."""
    return date.today()


def pobierz(
    waluta: str,
    na_dzien: date,
    client: httpx.Client | None = None,
    *,
    tylko_ten_dzien: bool = False,
    nie_pozniej_niz_dzien: bool = False,
) -> WynikKursu:
    """Kurs średni NBP tabeli A z ostatniego dnia roboczego poprzedzającego
    `na_dzien`, z numerem tabeli i datą publikacji. Tylko na polecenie;
    wynik jest propozycją do zatwierdzenia.

    `tylko_ten_dzien=True` bierze tabelę ogłoszoną DOKŁADNIE na `na_dzien`
    (patrz `kurs_dnia`) i nigdy nie schodzi wstecz.
    `nie_pozniej_niz_dzien=True` bierze tabelę ogłoszoną na `na_dzien` albo,
    gdy tego dnia NBP nie ogłosił tabeli, najbliższą wcześniejszą (patrz
    `kurs_obowiazujacy`). Wyjątek: dzisiejszy dzień roboczy bez tabeli to `blad`,
    a nie tabela z dnia wcześniejszego."""
    kod = waluta.strip().upper()
    if not _KOD_WALUTY.fullmatch(kod):
        raise NieprawidloweDaneError(
            f"Waluta {waluta!r} to nie trzyliterowy kod (np. EUR, USD, PLN)."
        )
    if na_dzien > _dzis():
        raise NieprawidloweDaneError(
            f"Data {na_dzien.isoformat()} jest z przyszłości — NBP nie ogłosił "
            "jeszcze kursu na nieistniejący dzień."
        )

    wlasny_klient = client is None
    http = client or httpx.Client(timeout=_HTTP_TIMEOUT_S)
    try:
        dzien = na_dzien if (tylko_ten_dzien or nie_pozniej_niz_dzien) else na_dzien - timedelta(days=1)
        for _ in range(MAX_DNI_WSTECZ):
            try:
                odp = http.get(f"{_BASE_URL}/{dzien.isoformat()}/", params={"format": "json"})
                odp.raise_for_status()
                tabele = json.loads(odp.text, parse_float=Decimal)
            except httpx.HTTPStatusError as exc:
                if exc.response.status_code == 404:
                    if tylko_ten_dzien:
                        return WynikKursu(
                            waluta=kod,
                            na_dzien=na_dzien,
                            blad=(
                                f"NBP nie ogłosił tabeli A na dzień {dzien.isoformat()} "
                                "(weekend, święto albo dzień, którego tabela jeszcze "
                                "nie istnieje). Przepis wskazuje ten dzień, więc program "
                                "nie szuka kursu z innego dnia."
                            ),
                        )
                    # Dzisiejsza tabela dnia roboczego może jeszcze nie wyjść: wtedy
                    # kurs z wczoraj byłby po cichu podstawiony pod dzisiejszy dzień.
                    if (
                        nie_pozniej_niz_dzien
                        and dzien == _dzis()
                        and dzien.weekday() < 5
                        and dzien not in swieta_ustawowe(dzien.year)
                    ):
                        return WynikKursu(
                            waluta=kod,
                            na_dzien=na_dzien,
                            blad=(
                                "tabela na dziś nie jest jeszcze ogłoszona (NBP zwykle ogłasza "
                                "ją w dni robocze około 12:15). Program nie bierze kursu z "
                                "wcześniejszego dnia zamiast dzisiejszego. Uruchom wycenę "
                                "ponownie po 12:15."
                            ),
                        )
                    # Brak publikacji w tym dniu (weekend, święta) —
                    # schodzimy do dnia wcześniejszego, w granicy limitu.
                    dzien -= timedelta(days=1)
                    continue
                return WynikKursu(waluta=kod, na_dzien=na_dzien, blad=str(exc))
            except (httpx.HTTPError, ValueError) as exc:
                return WynikKursu(waluta=kod, na_dzien=na_dzien, blad=str(exc))
            if not tabele or not isinstance(tabele[0], dict):
                return WynikKursu(
                    waluta=kod,
                    na_dzien=na_dzien,
                    blad="Odpowiedź NBP nie zawiera tabeli kursów w znanym kształcie.",
                )
            tabela = tabele[0]
            numer, data_tabeli = tabela.get("no"), tabela.get("effectiveDate")
            if not isinstance(numer, str) or not isinstance(data_tabeli, str):
                return WynikKursu(
                    waluta=kod,
                    na_dzien=na_dzien,
                    blad=(
                        "Odpowiedź NBP nie ma numeru tabeli albo daty publikacji — "
                        "bez nich kurs nie nadaje się do przepisania (dowód źródła "
                        "byłby niepełny), więc program nie zgaduje."
                    ),
                )
            try:
                publikacja = date.fromisoformat(data_tabeli)
            except ValueError:
                return WynikKursu(
                    waluta=kod,
                    na_dzien=na_dzien,
                    blad=f"NBP podał datę tabeli {data_tabeli!r}, której program nie umie odczytać.",
                )
            pozycja = next(
                (r for r in tabela.get("rates", ()) if r.get("code") == kod), None
            )
            if pozycja is None:
                return WynikKursu(
                    waluta=kod,
                    na_dzien=na_dzien,
                    blad=(
                        f"NBP w tabeli {numer} nie ogłasza kursu {kod} "
                        "(waluty nie ma w tabeli A). Sprawdź kod waluty."
                    ),
                )
            kurs = pozycja.get("mid")
            if not isinstance(kurs, Decimal):
                return WynikKursu(
                    waluta=kod,
                    na_dzien=na_dzien,
                    blad=(
                        f"Odpowiedź NBP dla {kod} nie ma kursu w znanym kształcie — "
                        "program nie zgaduje z pola, którego nie rozumie."
                    ),
                )
            return WynikKursu(
                waluta=kod,
                na_dzien=na_dzien,
                kurs=kurs,
                tabela=numer,
                data_publikacji=publikacja,
            )
        return WynikKursu(
            waluta=kod,
            na_dzien=na_dzien,
            blad=(
                f"W {MAX_DNI_WSTECZ} dniach wstecz od {(na_dzien - timedelta(days=0 if nie_pozniej_niz_dzien else 1)).isoformat()} "
                "NBP nie ma tabeli A w API (dane od 2002-01-02; od tego czasu tabela "
                "jest w każdy dzień roboczy). Tego program nie przeskoczy: kurs z "
                "odległego dnia nie byłby kursem z ostatniego dnia roboczego "
                "(art. 31a ust. 1 ustawy o VAT). Sprawdź datę; jeśli jest poprawna "
                "i wczoraj był dzień roboczy — spróbuj za chwilę."
            ),
        )
    finally:
        if wlasny_klient:
            http.close()


def kurs_dnia(
    waluta: str,
    dzien: date,
    client: httpx.Client | None = None,
) -> WynikKursu:
    """Kurs średni NBP OGŁOSZONY NA `dzien` (tabela o tej dacie publikacji).

    To jest kurs z dnia, który wskazuje przepis, np. „średnim kursem
    ogłoszonym na pierwszy dzień roboczy roku podatkowego” (art. 19 ust. 1
    pkt 2 lit. a ustawy o CIT). Dlatego nie schodzi wstecz jak `pobierz`:
    dzień bez tabeli (weekend, święto, dzień jeszcze nieogłoszony) to
    błąd, a nie kurs z innego dnia. Dnia z przyszłości odmawia `pobierz`,
    bo NBP jeszcze nie ogłosił tabeli. Tak samo jak `pobierz`: sieć rusza
    tylko na polecenie, a awaria wraca w `blad`."""
    return pobierz(waluta, dzien, client, tylko_ten_dzien=True)


def kurs_obowiazujacy(
    waluta: str,
    dzien: date,
    client: httpx.Client | None = None,
) -> WynikKursu:
    """Średni kurs NBP obowiązujący na `dzien`: ostatnia tabela A ogłoszona nie później niż
    ten dzień. Tak liczy wycenę bilansową zobowiązań w walucie (UoR art. 30 ust. 1), która
    bierze kurs z dnia bilansowego, a w weekend lub święto z ostatniego dnia publikacji przed nim.

    Różni się od `pobierz` tym, że zaczyna od `dzien` (a nie od dnia wcześniejszego), i od
    `kurs_dnia` tym, że schodzi wstecz w granicy `MAX_DNI_WSTECZ`. Brak kursu to `blad`, a nie
    kurs z innego dnia. Dzień roboczy bez tabeli, gdy to dzisiaj, też jest `blad`: tabela może
    wyjść dopiero w ciągu dnia."""
    return pobierz(waluta, dzien, client, nie_pozniej_niz_dzien=True)


def przelicz_na_zlote(kwota: Decimal, kurs: Decimal) -> Decimal:
    """Kwota w walucie obcej przeliczona na złote kursem średnim NBP, do grosza (połówki w górę).

    Jedna reguła dla odbioru z KSeF, dla uzupełnienia kursu i dla księgowania dekretu, żeby
    `netto_pln` nie zależało od drogi, którą kurs wszedł do bazy."""
    return (kwota * kurs).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def przelicz_euro(kwota_euro: Decimal, kurs: Decimal) -> Decimal:
    """Kwota w euro przeliczona na złote kursem NBP, w zaokrągleniu do 1000 zł.

    Zaokrąglenie jest arytmetyczne (łącznie z połową w górę), bo tak
    czytamy „w zaokrągleniu do 1000 zł” w przepisach o limitach euro.
    Przelicza wołający, który zna przepis: to on wybiera kwotę w euro i
    dzień kursu (np. dzień roboczy roku podatkowego), a kurs bierze z
    `kurs_dnia` albo z zapisu, który wcześniej potwierdził człowiek. Funkcja
    nie woła sieci i nie zgaduje kursu: kurs ma być dodatni."""
    if kurs <= 0:
        raise NieprawidloweDaneError(
            f"Kurs {kurs} nie może być zerowy ani ujemny, więc kwoty w złotych "
            "nie da się policzyć."
        )
    tysiace = (kwota_euro * kurs / Decimal(1000)).quantize(Decimal(1), rounding=ROUND_HALF_UP)
    return tysiace * Decimal(1000)
