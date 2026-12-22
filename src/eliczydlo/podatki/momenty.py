"""Kiedy powstaje przychód w PIT, a kiedy obowiązek podatkowy w VAT
.

Te dwie daty NIE są tą samą datą i przy usługach budowlanych potrafią
wypaść w różnych miesiącach. Usługa wykonana 28.09 i zafakturowana 20.10
należy do JPK_V7M za październik, ale do przychodu PIT za wrzesień. Przy
kwotach z jednostek faktur budowlanych to nie jest zaokrąglenie — to
różnica w dwóch osobnych deklaracjach.

Do program księgował przychód po dacie WYSTAWIENIA, a rejestr
VAT zasilał po dacie SPRZEDAŻY. Obie te reguły są odwrotnością tego, co
mówią przepisy dla usług budowlanych, więc przełom miesiąca rozjeżdżał
księgę i deklarację jednocześnie, i to w przeciwne strony.

Podstawy prawne:

* PIT — art. 14 ust. 1c ustawy o podatku dochodowym od osób fizycznych:
  przychód powstaje w dniu wykonania usługi (albo częściowego
  wykonania), NIE PÓŹNIEJ niż w dniu wystawienia faktury albo
  uregulowania należności. Czyli: najwcześniejsza z tych trzech dat.
* VAT, zasada ogólna — art. 19a ust. 1: obowiązek powstaje z chwilą
  wykonania usługi.
* VAT, usługi budowlane i budowlano-montażowe na rzecz podatnika —
  art. 19a ust. 5 pkt 3 lit. a: obowiązek powstaje z chwilą WYSTAWIENIA
  faktury.
* VAT, faktura budowlana niewystawiona albo wystawiona po terminie —
  art. 19a ust. 7 w związku z art. 106i ust. 3 pkt 1: obowiązek powstaje
  z upływem terminu na wystawienie faktury, czyli 30. dnia od wykonania
  usługi. Bez tej reguły spóźnione fakturowanie przesuwałoby obowiązek
  podatkowy w nieskończoność, co byłoby zbyt piękne, żeby było prawdziwe.

Moduł jest CZYSTĄ ARYTMETYKĄ DAT — bez bazy, bez konfiguracji, bez
wyjątków domenowych. Dzięki temu każdą z tych reguł da się sprawdzić
testem na samych datach, a nie przez postawienie całej faktury."""

from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta

from eliczydlo.podatki import rejestr_regul
from eliczydlo.terminarz.model import przesun_na_dzien_roboczy


def _termin_faktury_budowlanej(dzien: date) -> timedelta:
    """Termin na wystawienie faktury za usługę budowlaną: dni od dnia wykonania usługi
    (art. 106i ust. 3 pkt 1 ustawy o VAT), czytane z rejestru reguł na dzień wykonania."""
    return timedelta(days=int(rejestr_regul.wartosc(rejestr_regul.VAT_DNI_FAKTURY_BUDOWLANEJ, dzien)))


def data_przychodu_pit(
    data_wykonania: date,
    data_wystawienia: date,
    data_zaplaty: date | None = None,
    *,
    okresowa: bool = False,
) -> date:
    """Dzień powstania przychodu w PIT — art. 14 ust. 1c ustawy o PIT.

    Najwcześniejsza z dat: wykonania usługi, wystawienia faktury,
    uregulowania należności. `data_zaplaty` jest opcjonalna, bo w chwili
    wystawiania faktury sprzedaży zapłaty zwykle jeszcze nie ma — a gdy
    jest (przedpłata), to ona wyznacza moment.

    Usługa rozliczana w okresach rozliczeniowych (`okresowa`, art. 14 ust. 1e):
    dniem powstania przychodu jest ostatni dzień okresu, czyli data sprzedaży
    na fakturze. Wystawienie i zapłata wtedy nie wyznaczają daty ("z zastrzeżeniem
    ust. 1e"), więc żadnej z nich tu nie bierzemy.

    Typowa faktura, gdzie wykonanie i wystawienie wypadają tego samego
    dnia, daje ten sam wynik co poprzednia reguła. Różnica pojawia się
    wyłącznie przy rozjeździe dat — czyli tam, gdzie poprzednia reguła
    była po prostu błędna."""
    if okresowa:
        return data_wykonania
    kandydaci = [data_wykonania, data_wystawienia]
    if data_zaplaty is not None:
        kandydaci.append(data_zaplaty)
    return min(kandydaci)


def dzien_przychodu_faktury(
    data_sprzedazy: date | None, data_wystawienia: date, *, okresowa: bool = False
) -> date:
    """Dzień przychodu faktury sprzedaży w KPiR: jedna reguła dla zapisu przy
    wystawieniu, dla domknięcia księgowania (wznowienie planu, `dokoncz-ksiegowanie`)
    i dla sprawdzenia miesiąca przed numerem. Pusta data sprzedaży (wiersz z importu)
    znaczy datę wystawienia, ale nie przy usłudze okresowej: jej koniec okresu to
    właśnie data sprzedaży, więc bez niej program nie wie, który dzień wziąć."""
    if okresowa and data_sprzedazy is None:
        raise ValueError("usługa okresowa wymaga daty sprzedaży (koniec okresu rozliczeniowego)")
    return data_przychodu_pit(
        data_sprzedazy or data_wystawienia, data_wystawienia, okresowa=okresowa
    )


def budowlana_na_rzecz_podatnika(usluga_budowlana: bool, nabywca_rodzaj_id: str) -> bool:
    """Czy usługa jest budowlana z art. 19a ust. 5 pkt 3 lit. a: budowlana i wykonana na rzecz podatnika
    albo osoby prawnej (art. 106b ust. 1 pkt 1 ustawy o VAT). Nabywca z numerem (`nip`, `vat_ue`, `nr_id`) traktowany
    jest jako podatnik albo osoba prawna. Nabywca `brak_id` jest poza tą regułą, więc obowiązek idzie z zasady
    ogólnej z art. 19a ust. 1."""
    return usluga_budowlana and nabywca_rodzaj_id != "brak_id"


def znacznik_budowlany_wiaze(*, usluga_budowlana: bool, tryb_vat: str) -> bool:
    """Czy znacznik usługi budowlanej przesuwa obowiązek podatkowy na dzień wystawienia faktury.

    Tylko w fakturze z VAT. Art. 19a ust. 5 pkt 3 lit. a odnosi się do przypadków z art. 106b ust. 1,
    a art. 106b ust. 2 wyłącza z obowiązku wystawienia faktury sprzedaż zwolnioną z art. 113 ust. 1 i 9.
    Przy sprzedaży zwolnionej obowiązuje więc zasada ogólna (art. 19a ust. 1): dzień wykonania."""
    return usluga_budowlana and tryb_vat == "vat"


def data_obowiazku_vat(
    data_wykonania: date,
    data_wystawienia: date,
    *,
    usluga_budowlana: bool,
    nabywca_rodzaj_id: str,
    data_zaplaty: date | None = None,
    wewnatrzwspolnotowa_dostawa: bool = False,
    usluga_art19a_5pkt4: bool = False,
    termin_platnosci: date | None = None,
) -> date:
    """Dzień powstania obowiązku podatkowego w VAT.

    Usługi i dostawy z art. 19a ust. 5 pkt 4 (`usluga_art19a_5pkt4`: najem, dzierżawa, leasing, telekomunikacja,
    ochrona, stała obsługa prawna i biurowa, dystrybucja, energia, gaz): obowiązek powstaje z wystawieniem faktury,
    nie później niż z upływem terminu płatności (ust. 5 pkt 4 i ust. 7). Zapłata przed wykonaniem (ust. 8) ich nie
    dotyczy, bo ust. 8 pkt 2 wyłącza ten rodzaj. Termin płatności jest wtedy wymagany.

    Dla usług budowlanych na rzecz podatnika liczy się data
    WYSTAWIENIA faktury (art. 19a ust. 5 pkt 3 lit. a), ale nie później
    niż 30. dzień od wykonania usługi (art. 19a ust. 7 w zw. z art. 106i
    ust. 3 pkt 1). Dla pozostałych usług obowiązuje zasada ogólna z art.
    19a ust. 1 — chwila wykonania. Regułę budowlaną wyłącza nabywca `brak_id`
    (`budowlana_na_rzecz_podatnika`); `nabywca_rodzaj_id` jest wymagany, bo bez niego
    nie wiadomo, czy regułę stosować.

    Zapłata otrzymana PRZED wykonaniem usługi (zaliczka, przedpłata,
    zadatek — art. 19a ust. 8) wyprzedza obie reguły w zakresie
    otrzymanej kwoty. Program nie rozbija dziś faktury na część
    zaliczkową i resztę, więc argument jest przyjmowany i uwzględniany
    tylko wtedy, gdy zapłata poprzedza wykonanie — świadomie
    upraszczające, ale w bezpieczną stronę: obowiązek wypada wcześniej,
    nie później.

    Uwaga: ta funkcja NIE rozstrzyga, czy dana usługa jest budowlana.
    To jest decyzja podatnika o treści konkretnej faktury i przychodzi
    tu gotowa, znacznikiem."""
    if usluga_art19a_5pkt4:
        # Art. 19a ust. 5 pkt 4 lit. b (najem, dzierżawa, leasing, stała obsługa prawna i biurowa, telekomunikacja,
        # ochrona, dystrybucja): obowiązek z wystawieniem faktury, a gdy faktura spóźniona, z upływem terminu
        # płatności (ust. 7 w zw. z art. 106i ust. 3 pkt 4). Zaliczka go nie rodzi (ust. 8 pkt 2), więc niżej nie
        # bierzemy `data_zaplaty`. Bez terminu płatności nie ma daty z ust. 7, więc program nie zgaduje.
        if termin_platnosci is None:
            raise ValueError("usługa z art. 19a ust. 5 pkt 4 wymaga terminu płatności")
        return min(data_wystawienia, termin_platnosci)
    if data_zaplaty is not None and data_zaplaty < data_wykonania:
        return data_zaplaty
    if wewnatrzwspolnotowa_dostawa:
        return obowiazek_wdt(data_wykonania, data_wystawienia)
    if not budowlana_na_rzecz_podatnika(usluga_budowlana, nabywca_rodzaj_id):
        return data_wykonania
    return min(
        data_wystawienia,
        przesun_na_dzien_roboczy(data_wykonania + _termin_faktury_budowlanej(data_wykonania)),
    )


def termin_wystawienia_faktury(
    data_sprzedazy: date, *, usluga_budowlana: bool, nabywca_rodzaj_id: str
) -> date:
    """Ostatni dzień, w którym faktura może być wystawiona według art. 106i ust. 1 i 3
    ustawy o VAT: 15. dzień miesiąca następującego po miesiącu dostawy lub wykonania usługi.
    Usługa budowlana: 30 dni od dnia wykonania (ust. 3 pkt 1). Gdy ostatni dzień terminu
    przypada na sobotę albo dzień ustawowo wolny, termin przechodzi na następny dzień roboczy
    (art. 12 § 5 Ordynacji podatkowej; ustawa o VAT nie wyłącza tej zasady dla art. 106i)."""
    if budowlana_na_rzecz_podatnika(usluga_budowlana, nabywca_rodzaj_id):
        return przesun_na_dzien_roboczy(data_sprzedazy + _termin_faktury_budowlanej(data_sprzedazy))
    if data_sprzedazy.month == 12:
        return przesun_na_dzien_roboczy(date(data_sprzedazy.year + 1, 1, 15))
    return przesun_na_dzien_roboczy(date(data_sprzedazy.year, data_sprzedazy.month + 1, 15))


def obowiazek_wdt(data_dostawy: date, data_wystawienia: date) -> date:
    """Obowiązek podatkowy w wewnątrzwspólnotowej dostawie towarów — art. 20 ust. 1
    ustawy o VAT: z chwilą wystawienia faktury, najpóźniej 15. dnia miesiąca
    następującego po miesiącu dostawy. Art. 19a ust. 1 odsyła tu wprost ("z
    zastrzeżeniem ... art. 20"), więc chwila dostawy nie jest tu miarodajna.
    Płatność z góry (art. 19a ust. 8) obsługuje `data_obowiazku_vat` przed tą gałęzią."""
    if data_dostawy.month == 12:
        termin = date(data_dostawy.year + 1, 1, 15)
    else:
        termin = date(data_dostawy.year, data_dostawy.month + 1, 15)
    # Ten sam termin co faktura z art. 106i ust. 1: dzień wolny przechodzi na dzień roboczy.
    return min(data_wystawienia, przesun_na_dzien_roboczy(termin))


def _ostatnia_niedziela(rok: int, miesiac: int) -> date:
    """Ostatnia niedziela miesiąca 31-dniowego (marzec, październik)."""
    ostatni = date(rok, miesiac, 31)
    return ostatni - timedelta(days=(ostatni.weekday() + 1) % 7)


def _przesuniecie_polski(utc: datetime) -> timedelta:
    """Przesunięcie czasu polskiego względem UTC w chwili `utc` (aware): +2 h latem, +1 h zimą."""
    poczatek_lata = datetime.combine(_ostatnia_niedziela(utc.year, 3), time(1), tzinfo=UTC)
    koniec_lata = datetime.combine(_ostatnia_niedziela(utc.year, 10), time(1), tzinfo=UTC)
    return timedelta(hours=2 if poczatek_lata <= utc < koniec_lata else 1)


def czas_w_polsce(znacznik: str) -> datetime:
    """Czas ścienny w Polsce (bez strefy) dla chwili ze strefą, np. znacznika z dziennika
    (`2026-08-04T14:00:00.000Z` to 16:00). Bez strefy w znaczniku to odmowa, jak w `dzien_w_polsce`."""
    chwila = datetime.fromisoformat(znacznik)
    if chwila.tzinfo is None:
        raise ValueError(f"Chwila bez strefy czasowej: {znacznik!r}")
    utc = chwila.astimezone(UTC)
    return (utc + _przesuniecie_polski(utc)).replace(tzinfo=None)


def poczatek_okresu_utc(okres: str) -> datetime:
    """Chwila UTC, w której zaczyna się miesiąc `okres` (RRRR-MM) według czasu polskiego.

    Północ 1. dnia miesiąca nigdy nie leży przy zmianie czasu (ta jest w niedzielę o 01:00 UTC),
    więc przesunięcie bierze się z chwili sprzed północy w UTC, z tej samej reguły co `czas_w_polsce`."""
    rok, miesiac = int(okres[:4]), int(okres[5:7])
    polnoc_jak_utc = datetime(rok, miesiac, 1, tzinfo=UTC)
    return polnoc_jak_utc - _przesuniecie_polski(polnoc_jak_utc - timedelta(hours=1))


def dzien_w_polsce(znacznik: str) -> date:
    """Dzień kalendarzowy w Polsce dla chwili zapisanej przez KSeF.

    KSeF podaje chwilę ze strefą (`2026-11-04T06:57:34.088427+00:00`, przykładowa
    faktura zakupu), a `DataWplywu` w JPK_V7M (typ `TDataT`) i okres
    rejestru zakupu to dzień w Polsce. Czas letni według dyrektywy 2000/84/WE:
    od ostatniej niedzieli marca do ostatniej niedzieli października, zmiana o
    01:00 UTC. Bez `zoneinfo`, bo na Windows wymaga pakietu `tzdata`, którego
    program nie ma. Sam dzień (`2026-03-10`) wraca bez zmian; chwila bez strefy
    to odmowa, bo nie wiadomo, w jakim czasie ją zapisano (reguła 5)."""
    if len(znacznik) == 10:
        return date.fromisoformat(znacznik)
    return czas_w_polsce(znacznik).date()


def obowiazek_bez_faktury(data_dostawy: date) -> date:
    """Obowiązek podatkowy bez wystawionej faktury (przemieszczenie własnego towaru, konwersja
    call-off): art. 20 ust. 1 i 5 ustawy o VAT, czyli 15. dzień miesiąca następującego po miesiącu
    dostawy albo WNT. Dokument WEW nie jest fakturą, więc nie przesuwa tego terminu."""
    return obowiazek_wdt(data_dostawy, date.max)


def okres_miesieczny(dzien: date) -> str:
    """Etykieta okresu 'YYYY-MM' — jedyne miejsce zamieniające datę
    momentu podatkowego na okres deklaracji i wpisu w księdze."""
    return dzien.strftime("%Y-%m")
