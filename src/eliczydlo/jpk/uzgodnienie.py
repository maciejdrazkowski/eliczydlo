"""Uzgodnienie KPIR <-> JPK_V7M — zadanie Stały test
antyrozjazdowy: suma netto sprzedaży w JPK_V7M za okres MUSI się zgadzać z sumą kolumny 9 KPIR za ten sam
okres, z tolerancją tylko na różnice z nazwaną przyczyną (każda wypisana w raporcie, nie ukryta w liczbie).

Strona JPK to ewidencja `jpk.dane.zbierz` za okres, czyli te same wiersze co w pliku: faktury krajowe, WDT i eksport
ze stawką krajową, części z metody kasowej (z dni zapłaty), raporty kasy RO, dokumenty wewnętrzne WEW, import usług
i dostawy z art. 17. Faktura do paragonu (FP) jest poza sumami, bo sprzedaż jest już w raporcie kasy RO.

Raporty kasy RO i przychód bez faktury w KPiR (`zrodlo_id` pusty) nie mają wiersza faktury, więc zestawia się je
w jednej puli. Zaliczki (ZAL) są w JPK w miesiącu wystawienia, a w KPiR dopiero jako pełne netto zamówienia
w fakturze ROZ. Sprzedaż w procedurze OSS jest poza JPK (w VIU-DO), a w KPiR: tę część faktury czyta się
z `oss_netto` wiersza rejestru.

`jpk` jest czystym konsumentem — ten moduł tylko czyta `kpir_wpis`, rejestr VAT i ewidencję JPK, niczego nie zapisuje."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal

from eliczydlo.jpk import dane as jpk_dane
from eliczydlo.jpk.dane import WierszSprzedazy
from eliczydlo.rejestr_vat import nabycie as rv_nabycie


@dataclass(frozen=True)
class RaportUzgodnienia:
    okres: str
    suma_kpir_kol9: Decimal
    suma_jpk_netto_sprzedaz: Decimal
    wyjasnienia: tuple[str, ...]
    roznica_niewyjasniona: Decimal
    #: Każda pozycja bez wyjaśnienia, także gdy jej różnica znosi się z inną. Suma różnic tego nie widzi.
    niewyjasnione: tuple[str, ...]

    @property
    def zgodne(self) -> bool:
        return not self.niewyjasnione and self.roznica_niewyjasniona == Decimal("0")

    def tekst_raportu(self) -> str:
        wiersze = [
            f"Uzgodnienie KPIR <-> JPK_V7M za okres {self.okres}",
            f"  suma KPIR kol.9 (Wartość sprzedanych towarów i usług): {self.suma_kpir_kol9} zł",
            f"  suma JPK_V7M netto sprzedaży (podstawy K_ z ewidencji, bez FP): {self.suma_jpk_netto_sprzedaz} zł",
        ]
        if not self.wyjasnienia:
            wiersze.append("  (brak pozycji wymagających wyjaśnienia)")
        else:
            wiersze.append("  wyjaśnienia pozycji:")
            wiersze.extend(f"    - {w}" for w in self.wyjasnienia)
        if self.zgodne:
            wiersze.append("  WYNIK: zero niewyjaśnionych rozbieżności.")
        elif self.roznica_niewyjasniona == Decimal("0"):
            wiersze.append(
                f"  WYNIK: {len(self.niewyjasnione)} pozycji niewyjaśnionych, ich różnice się znoszą "
                "— sprawdź ręcznie przed wysyłką."
            )
        else:
            wiersze.append(
                f"  WYNIK: ROZBIEŻNOŚĆ NIEWYJAŚNIONA: {self.roznica_niewyjasniona} zł "
                "— sprawdź ręcznie przed wysyłką."
            )
        return "\n".join(wiersze)


def _dec(wartosc: object) -> Decimal:
    if wartosc is None:
        return Decimal("0")
    return wartosc if isinstance(wartosc, Decimal) else Decimal(str(wartosc))


#: Kolumny sprzedaży z rejestru, które składają się na P_37 (JPK_V7M): K_11 zawiera np II,
#: a K_12 jest jego częścią, więc K_12 celowo nie wchodzi do podstawy.
_KOLUMNY_PODSTAWY = ("k_10", "k_11", "k_13", "k_15", "k_17", "k_19", "k_21", "k_22")
#: Podstawy wiersza ewidencji JPK: krajowe i WDT/eksport oraz import usług (K_27, K_29) i dostawa z art. 17 (K_31).
_KOLUMNY_PODSTAWY_JPK = _KOLUMNY_PODSTAWY + ("k_27", "k_29", "k_31")
_KOLUMNY_IMPORT_USLUG = ("k_27", "k_28", "k_29", "k_30")
_KOLUMNY_ART17 = ("k_31", "k_32")
_KOLUMNY_NABYCIA_TOWAROW = ("k_23", "k_24", "k_25", "k_26")
_GROSZ = Decimal("0.01")


def _podstawa(wiersz: sqlite3.Row) -> Decimal:
    return sum((_dec(wiersz[k]) for k in _KOLUMNY_PODSTAWY), Decimal("0"))


def _netto_jpk(wiersz: WierszSprzedazy) -> Decimal:
    return sum((wiersz.kwoty.get(k, Decimal("0")) for k in _KOLUMNY_PODSTAWY_JPK), Decimal("0"))


def _netto_pozycji(conn: sqlite3.Connection, faktura_id: int) -> Decimal:
    """Netto faktury w walucie z pozycji, ze znakiem wiersza. Korekta ma wiersze „przed” (`stan_przed`) i „po”, a
    sumy faktury są różnicą „po minus przed” (jak w `faktury.model`), więc wiersz „przed” idzie na minus."""
    return sum(
        (-_dec(w[0]) if w[1] else _dec(w[0]) for w in conn.execute(
            "SELECT wartosc_netto, stan_przed FROM pozycja_faktury_sprzedazy WHERE faktura_id = ?", (faktura_id,)
        ).fetchall()),
        Decimal("0"),
    )


def _oss_w_kpir(f: _Faktura) -> Decimal:
    """Część netto faktury w procedurze OSS, w złotych jak w KPiR. Przy walucie obcej udział liczy się z netto
    w złotych po kursie PIT z faktury (`netto_pln_kpir`), bo tą kwotą KPiR księguje całość. Kurs VAT dotyczy
    tylko części z JPK."""
    if f.oss_netto == 0:
        return Decimal("0")
    if f.waluta == "PLN":
        # Korekta w złotych z netto zero (przeniesienie kwoty między pozycją OSS a krajową) niesie w `oss_netto`
        # całą zmianę OSS, więc zerowe netto nie zeruje tego udziału.
        return f.oss_netto.quantize(_GROSZ, rounding=ROUND_HALF_UP)
    # Zerowe netto w walucie nie daje proporcji do policzenia (dzielenie przez zero), więc udział wynosi zero.
    if f.netto_waluty == 0:
        return Decimal("0")
    # Wiersz niesie złote po kursie VAT faktury, więc udział w walucie wraca tym kursem.
    oss_waluta = f.oss_netto / (f.kurs_vat or Decimal("1"))
    return (f.pit * oss_waluta / f.netto_waluty).quantize(_GROSZ, rounding=ROUND_HALF_UP)


def _podstawa_zaliczek(conn: sqlite3.Connection, rozliczenie_id: int) -> Decimal:
    """Podstawa z rejestru VAT zaliczek, które rozlicza faktura ROZ (art. 106f ust. 3 ustawy o VAT).
    ROZ rozlicza zaliczkę w stanie po korekcie (KOR_ZAL), więc wchodzą też korekty łańcucha
    `koryguje_fakture_id`. Zaliczka bez wiersza w rejestrze daje 0, a różnica zostaje niewyjaśniona."""
    wiersze = conn.execute(
        "WITH RECURSIVE ciag(id) AS ("
        "  SELECT zaliczka_id FROM rozliczenie_zaliczki WHERE rozliczenie_id = ?"
        "  UNION"
        "  SELECT f.id FROM faktura_sprzedazy AS f JOIN ciag AS c ON f.koryguje_fakture_id = c.id"
        ") SELECT r.k_10, r.k_11, r.k_13, r.k_15, r.k_17, r.k_19, r.k_21, r.k_22 "
        "FROM rejestr_vat_sprzedaz AS r JOIN ciag AS c ON r.faktura_sprzedazy_id = c.id",
        (rozliczenie_id,),
    ).fetchall()
    return sum((_podstawa(w) for w in wiersze), Decimal("0"))


def _przesuniecie_okresu(
    conn: sqlite3.Connection, faktura_id: int, okres: str, kwota: Decimal, *, kwota_z_kpir: bool
) -> str | None:
    """Ta sama faktura w innym okresie, z tą samą kwotą: przesunięcie, a nie brak.

    KPiR liczy przychód w dniu wykonania usługi, najpóźniej w dniu wystawienia faktury (art. 14 ust. 1c
    ustawy o PIT), a VAT w dniu powstania obowiązku, zwykle w dniu wykonania (art. 19a ust. 1 ustawy o VAT).
    Faktura wystawiona przed wykonaniem wypada więc w KPiR w miesiącu wystawienia, a w rejestrze w miesiącu
    wykonania. Kwota musi być równa: inna oznacza błąd zapisu i zostaje niewyjaśniona. Waluta obca też zostaje,
    bo kurs PIT i kurs VAT różnią się, a tu nie ma ich rozdziału."""
    faktura = conn.execute(
        "SELECT numer, data_wystawienia, data_sprzedazy, waluta FROM faktura_sprzedazy WHERE id = ?",
        (faktura_id,),
    ).fetchone()
    if faktura["waluta"] != "PLN":
        return None
    if kwota_z_kpir:
        for w in conn.execute(
            "SELECT okres AS okres_inny, k_10, k_11, k_13, k_15, k_17, k_19, k_21, k_22, oss_netto "
            "FROM rejestr_vat_sprzedaz WHERE faktura_sprzedazy_id = ? AND okres != ?",
            (faktura_id, okres),
        ).fetchall():
            if _podstawa(w) + _dec(w["oss_netto"]) == kwota:
                return _opis_przesuniecia(faktura, kpir=okres, rejestr=w["okres_inny"])
        return None
    for w in conn.execute(
        "SELECT miesiac AS okres_inny, kol9_wartosc_sprzedanych_towarow AS kwota FROM kpir_wpis "
        "WHERE zrodlo_typ = 'faktura_sprzedazy' AND zrodlo_id = ? AND miesiac != ?",
        (faktura_id, okres),
    ).fetchall():
        if _dec(w["kwota"]) == kwota:
            return _opis_przesuniecia(faktura, kpir=w["okres_inny"], rejestr=okres)
    return None


def _opis_przesuniecia(faktura: sqlite3.Row, *, kpir: str, rejestr: str) -> str:
    wykonana = faktura["data_sprzedazy"] or faktura["data_wystawienia"]
    return (
        f"faktura {faktura['numer']} (wystawiona {faktura['data_wystawienia']}, wykonana {wykonana}): "
        f"przesunięcie okresu, KPiR za {kpir}, rejestr VAT za {rejestr} — wyjaśnione."
    )


@dataclass(frozen=True)
class _Faktura:
    numer: str
    waluta: str
    #: `netto_pln_kpir`: kwota przychodu w KPiR po kursie PIT zapisanym na fakturze.
    pit: Decimal
    #: Netto faktury z jej wierszy rejestru, razem z częścią OSS wyjętą z kolumn K. Przy metodzie kasowej wiersz
    #: niesie całą fakturę.
    netto_rejestru: Decimal
    #: Netto w złotych pozycji w procedurze OSS, wyjęte z JPK (kolumna `oss_netto` wiersza). KPiR ma całą fakturę.
    oss_netto: Decimal
    #: Kurs VAT faktury (`kurs_nbp`), którym wiersz przeliczył kwoty; `None` dla faktury w złotych.
    kurs_vat: Decimal | None
    #: Netto całej faktury w walucie faktury (suma pozycji).
    netto_waluty: Decimal
    #: Wiersz bez ani jednej kwoty K to sprzedaż zwolniona SME albo w procedurze OSS: poza JPK, ale w KPiR.
    bez_kwot: bool
    #: ZAL albo korekta ZAL (FK wskazująca ZAL): zaliczka nie jest przychodem w KPiR.
    zaliczkowa: bool
    #: ROZ: KPiR ma pełne netto zamówienia, a JPK resztę po odjęciu zaliczek.
    rozliczeniowa: bool
    #: Metoda kasowa (art. 21 ust. 1 ustawy o VAT): JPK wykazuje części z dni zapłaty.
    kasowa: bool
    #: Faktura do paragonu: sprzedaż jest już w raporcie kasy RO, więc poza sumami JPK.
    fp: bool
    #: WDT albo eksport (K_21 albo K_22): JPK wykazuje dostawę w okresie wg dowodu wywozu.
    wywoz: bool


def _faktura(conn: sqlite3.Connection, faktura_id: int) -> _Faktura | None:
    dane = conn.execute(
        "SELECT f.numer, f.seria, kor.seria AS seria_korygowanej, f.waluta, f.netto_pln_kpir, "
        "f.faktura_do_paragonu, f.kurs_nbp FROM faktura_sprzedazy AS f "
        "LEFT JOIN faktura_sprzedazy AS kor ON kor.id = f.koryguje_fakture_id WHERE f.id = ?",
        (faktura_id,),
    ).fetchone()
    if dane is None:
        return None
    wiersze = conn.execute(
        "SELECT * FROM rejestr_vat_sprzedaz WHERE faktura_sprzedazy_id = ?", (faktura_id,)
    ).fetchall()
    oss_netto = sum((_dec(w["oss_netto"]) for w in wiersze), Decimal("0"))
    return _Faktura(
        numer=dane["numer"],
        waluta=dane["waluta"],
        pit=_dec(dane["netto_pln_kpir"]),
        netto_rejestru=sum((_podstawa(w) for w in wiersze), Decimal("0")) + oss_netto,
        oss_netto=oss_netto,
        kurs_vat=None if dane["kurs_nbp"] is None else _dec(dane["kurs_nbp"]),
        netto_waluty=_netto_pozycji(conn, faktura_id),
        bez_kwot=bool(wiersze)
        and not any(any(w[k] is not None for k in _KOLUMNY_PODSTAWY) for w in wiersze),
        zaliczkowa=dane["seria"] == "ZAL" or (dane["seria"] == "FK" and dane["seria_korygowanej"] == "ZAL"),
        rozliczeniowa=dane["seria"] == "ROZ",
        kasowa=any(w["kasowa"] for w in wiersze),
        fp=bool(dane["faktura_do_paragonu"]),
        wywoz=any(w["k_21"] is not None or w["k_22"] is not None for w in wiersze),
    )


def _miesiac_po(okres: str, n: int) -> str:
    rok, miesiac = (int(x) for x in okres.split("-"))
    indeks = rok * 12 + miesiac - 1 + n
    return f"{indeks // 12:04d}-{indeks % 12 + 1:02d}"


def _wywoz_w_miesiacu(
    conn: sqlite3.Connection, miesiac: str, wywoz: dict[str, set[int]]
) -> set[int]:
    """Id faktur sprzedaży, których wywóz JPK wykazuje w `miesiac`. Odczyt idzie raz na miesiąc w ramach
    jednego `uzgodnij`: słownik `wywoz` żyje tylko przez to wywołanie."""
    if miesiac not in wywoz:
        wiersze, _odmowy = rv_nabycie.wywoz_do_okresu(conn, miesiac)
        wywoz[miesiac] = {w["faktura_sprzedazy_id"] for w, _kwoty in wiersze}
    return wywoz[miesiac]


def _miesiac_wywozu_w_jpk(
    conn: sqlite3.Connection, faktura_id: int, okres: str, wywoz: dict[str, set[int]]
) -> str | None:
    """Miesiąc po `okres`, w którym JPK wykazuje WDT albo eksport tej faktury (dowód wywozu). Sprawdza ten
    sam odczyt co `jpk.dane.zbierz` (`rejestr_vat.nabycie.wywoz_do_okresu`), do pięciu miesięcy naprzód."""
    for n in range(1, 6):
        miesiac = _miesiac_po(okres, n)
        if faktura_id in _wywoz_w_miesiacu(conn, miesiac, wywoz):
            return miesiac
    return None


def _kpir_inny_miesiac(conn: sqlite3.Connection, faktura_id: int, okres: str) -> tuple[str, Decimal] | None:
    """Pierwszy wpis KPiR tej faktury w innym miesiącu niż `okres`: miesiąc i kwota kol. 9."""
    wiersz = conn.execute(
        "SELECT miesiac, kol9_wartosc_sprzedanych_towarow AS kwota FROM kpir_wpis "
        "WHERE zrodlo_typ = 'faktura_sprzedazy' AND zrodlo_id = ? AND miesiac != ? ORDER BY miesiac LIMIT 1",
        (faktura_id, okres),
    ).fetchone()
    return None if wiersz is None else (wiersz["miesiac"], _dec(wiersz["kwota"]))


def _oczekiwana_kwota_kpir(f: _Faktura) -> Decimal:
    """Kwota przychodu, jaką KPiR ma mieć za fakturę: netto z rejestru w PLN, a w walucie kurs PIT z faktury."""
    return f.netto_rejestru if f.waluta == "PLN" else f.pit


def _niewyjasniona(wyjasnienia: list[str], niewyjasnione: list[str], tekst: str) -> None:
    """Pozycja bez wyjaśnienia: trafia do opisu raportu i do listy, od której zależy `zgodne`."""
    wyjasnienia.append(tekst)
    niewyjasnione.append(tekst)


def _wyjasnij_tylko_kpir(
    conn: sqlite3.Connection,
    faktura_id: int,
    f: _Faktura,
    kpir: Decimal,
    okres: str,
    wyjasnienia: list[str],
    niewyjasnione: list[str],
    wywoz: dict[str, set[int]],
) -> Decimal:
    """Przychód w KPiR bez wiersza w JPK za ten okres. Zwraca część różnicy (KPiR minus JPK) wyjaśnioną nazwanym
    powodem; niewyjaśniona zwraca zero, a różnica zostaje w sumie."""
    if f.bez_kwot:
        if kpir == f.pit:
            wyjasnienia.append(
                f"faktura_sprzedazy_id={faktura_id}: KPiR {kpir} zł, bez kwot w JPK (zwolnienie SME poza "
                "K_10, K_11 i K_21, art. 86 ust. 8 pkt 1 ustawy o VAT, albo sprzedaż w procedurze OSS, która "
                "jest w VIU-DO) — wyjaśnione."
            )
            return kpir
        _niewyjasniona(
            wyjasnienia,
            niewyjasnione,
            f"faktura_sprzedazy_id={faktura_id} (bez kwot w JPK): KPiR {kpir} zł nie zgadza się "
            f"z kwotą faktury ({f.pit} zł) — różnica NIEWYJAŚNIONA.",
        )
        return Decimal("0")
    if f.fp or f.kasowa or f.wywoz:
        # Te trzy przypadki wyjaśniają cały przychód w KPiR, więc kwota musi być kwotą faktury, a nie dowolną liczbą.
        oczekiwana = _oczekiwana_kwota_kpir(f)
        if kpir != oczekiwana:
            _niewyjasniona(
                wyjasnienia,
                niewyjasnione,
                f"faktura_sprzedazy_id={faktura_id} ({f.numer}): KPiR {kpir} zł nie zgadza się z kwotą faktury "
                f"({oczekiwana} zł) — różnica NIEWYJAŚNIONA.",
            )
            return Decimal("0")
    if f.fp:
        wyjasnienia.append(
            f"faktura {f.numer} (faktura do paragonu, FP): KPiR {kpir} zł, poza sumami JPK, bo sprzedaż jest "
            "już w raporcie kasy RO — wyjaśnione."
        )
        return kpir
    if f.kasowa:
        wyjasnienia.append(
            f"faktura {f.numer} (metoda kasowa, art. 21 ust. 1 ustawy o VAT): KPiR {kpir} zł za {okres}, "
            "a VAT wejdzie do JPK częściami z dni zapłaty — wyjaśnione."
        )
        return kpir
    if f.wywoz:
        miesiac = _miesiac_wywozu_w_jpk(conn, faktura_id, okres, wywoz)
        if miesiac is not None:
            wyjasnienia.append(
                f"faktura {f.numer} (WDT/eksport): KPiR {kpir} zł za {okres}, dostawa w JPK za {miesiac} "
                "wg dowodu wywozu — wyjaśnione."
            )
            return kpir
    przesuniecie = _przesuniecie_okresu(conn, faktura_id, okres, kpir, kwota_z_kpir=True)
    if przesuniecie is not None:
        wyjasnienia.append(przesuniecie)
        return kpir
    if f.wywoz:
        # Wiersz jest w rejestrze VAT, tylko dostawa nie weszła do pliku: ponowne zasilenie rejestru nic by nie dało.
        _niewyjasniona(
            wyjasnienia,
            niewyjasnione,
            f"faktura {f.numer} (WDT/eksport): KPiR {kpir} zł za {okres}, jest w rejestrze VAT, ale nie wchodzi do JPK "
            "za ten okres ani za pięć następnych miesięcy. Sprawdź dowód wywozu, stawkę krajową i częstotliwość JPK "
            "w kartotece VAT — NIEWYJAŚNIONA.",
        )
        return Decimal("0")
    _niewyjasniona(
        wyjasnienia,
        niewyjasnione,
        f"kpir_wpis faktura_sprzedazy_id={faktura_id} ({f.numer}): {kpir} zł — BRAK w rejestrze VAT za ten okres "
        "(zasil: rejestr_vat.zasilanie_sprzedaz).",
    )
    return Decimal("0")


def _wyjasnij_tylko_jpk(
    conn: sqlite3.Connection,
    faktura_id: int,
    f: _Faktura,
    jpk: Decimal,
    okres: str,
    wyjasnienia: list[str],
    niewyjasnione: list[str],
) -> Decimal:
    """Wiersz JPK bez przychodu w KPiR za ten okres. Zwraca ujemną część różnicy wyjaśnioną nazwanym powodem."""
    if f.zaliczkowa:
        wyjasnienia.append(
            f"faktura_sprzedazy_id={faktura_id} ({f.numer}, zaliczka): {jpk} zł w JPK, bez wpisu KPiR — zaliczka nie "
            "jest przychodem (art. 14 ust. 3 pkt 1 ustawy o PIT), przychód wejdzie z fakturą rozliczeniową ROZ."
        )
        return -jpk
    if f.kasowa or f.wywoz:
        # Część kasowa z zapłaty albo WDT/eksport z dowodem w tym okresie, a przychód w KPiR wcześniej.
        inny = _kpir_inny_miesiac(conn, faktura_id, okres)
        if inny is not None:
            miesiac, kwota_kpir = inny
            oczekiwana = _oczekiwana_kwota_kpir(f)
            if kwota_kpir != oczekiwana:
                _niewyjasniona(
                    wyjasnienia,
                    niewyjasnione,
                    f"faktura_sprzedazy_id={faktura_id} ({f.numer}): KPiR {kwota_kpir} zł za {miesiac} nie zgadza "
                    f"się z kwotą faktury ({oczekiwana} zł) — różnica NIEWYJAŚNIONA.",
                )
                return Decimal("0")
            powod = "metoda kasowa, VAT z zapłaty" if f.kasowa else "WDT/eksport, VAT wg dowodu wywozu"
            wyjasnienia.append(
                f"faktura {f.numer} ({powod}): {jpk} zł w JPK za {okres}, przychód w KPiR za {miesiac} — wyjaśnione."
            )
            return -jpk
    oss = _oss_w_kpir(f)
    # Korekta w złotych z netto zero: KPiR nie dostaje wpisu (zero się nie księguje), a JPK niesie tylko część
    # przeniesioną z OSS. Ta równość (KPiR minus OSS równa się JPK, z KPiR zero) jest tą samą, co w `_wyjasnij_obie`.
    if f.waluta == "PLN" and oss != 0 and jpk == -oss:
        wyjasnienia.append(
            f"faktura {f.numer} (korekta z netto zero, przeniesienie z OSS): JPK {jpk} zł, KPiR 0 zł, "
            f"część OSS {oss} zł — wyjaśnione."
        )
        return -jpk
    # Wpis KPiR w innym miesiącu ma całą fakturę, także część OSS, której JPK nie wykazuje.
    przesuniecie = _przesuniecie_okresu(conn, faktura_id, okres, jpk + oss, kwota_z_kpir=False)
    if przesuniecie is not None:
        wyjasnienia.append(przesuniecie)
        return -jpk
    _niewyjasniona(
        wyjasnienia,
        niewyjasnione,
        f"rejestr_vat_sprzedaz faktura_sprzedazy_id={faktura_id}: {jpk} zł — "
        "BRAK odpowiadającego wpisu KPIR (kol.9) za ten okres.",
    )
    return Decimal("0")


def _wyjasnij_obie(
    conn: sqlite3.Connection,
    faktura_id: int,
    f: _Faktura,
    kpir: Decimal,
    jpk: Decimal,
    okres: str,
    wyjasnienia: list[str],
    niewyjasnione: list[str],
) -> Decimal:
    """Faktura w KPiR i w JPK za ten okres. Zwraca część różnicy (KPiR minus JPK) wyjaśnioną nazwanym powodem."""
    oss = _oss_w_kpir(f)
    if f.waluta == "PLN":
        if f.rozliczeniowa:
            # ROZ: KPiR ma pełne netto zamówienia, rejestr resztę. Różnica to zaliczki rozliczone tą fakturą.
            zaliczki = _podstawa_zaliczek(conn, faktura_id)
            if kpir - jpk == zaliczki:
                wyjasnienia.append(
                    f"faktura_sprzedazy_id={faktura_id} ({f.numer}, rozliczenie): KPiR {kpir} zł = JPK "
                    f"{jpk} zł + rozliczone zaliczki {zaliczki} zł — wyjaśnione."
                )
                return zaliczki
            _niewyjasniona(
                wyjasnienia,
                niewyjasnione,
                f"faktura_sprzedazy_id={faktura_id} ({f.numer}, rozliczenie): KPiR {kpir} zł, JPK "
                f"{jpk} zł, rozliczone zaliczki {zaliczki} zł — różnica NIEWYJAŚNIONA.",
            )
            return Decimal("0")
        if f.kasowa and kpir == f.netto_rejestru and Decimal("0") <= jpk <= kpir:
            # Metoda kasowa: KPiR ma cały przychód w miesiącu wystawienia, JPK część z zapłaty w tym okresie.
            wyjasnienia.append(
                f"faktura {f.numer} (metoda kasowa): KPiR {kpir} zł za cały przychód, JPK {jpk} zł z zapłat "
                f"w {okres} — reszta wejdzie z późniejszymi zapłatami, wyjaśnione."
            )
            return kpir - jpk
        if kpir - oss != jpk:
            _niewyjasniona(
                wyjasnienia,
                niewyjasnione,
                f"faktura_sprzedazy_id={faktura_id} ({f.numer}): KPiR {kpir} zł, JPK {jpk} zł — "
                "różnica NIEWYJAŚNIONA.",
            )
        if oss != 0:
            wyjasnienia.append(
                f"faktura_sprzedazy_id={faktura_id} ({f.numer}): {oss} zł netto w procedurze OSS, poza JPK "
                "(VIU-DO) — wyjaśnione."
            )
        return oss
    # Faktura w walucie obcej: KPiR liczy przychód po kursie PIT (art. 11a ust. 1 ustawy o PIT), rejestr po kursie
    # VAT (art. 31a ust. 1 i 2 ustawy o VAT). Różnica to skutek dwóch kursów, ale tylko wtedy, gdy KPiR ma kwotę
    # z kursu PIT zapisanego na fakturze. Inna kwota w KPiR to błąd zapisu i zostaje niewyjaśniona.
    if kpir != f.pit:
        _niewyjasniona(
            wyjasnienia,
            niewyjasnione,
            f"faktura_sprzedazy_id={faktura_id} w walucie {f.waluta}: KPiR {kpir} zł nie zgadza "
            f"się z kursem PIT z faktury ({f.pit} zł) — różnica NIEWYJAŚNIONA.",
        )
        return Decimal("0")
    zaliczki = _podstawa_zaliczek(conn, faktura_id) if f.rozliczeniowa else Decimal("0")
    if oss != 0:
        wyjasnienia.append(
            f"faktura_sprzedazy_id={faktura_id} ({f.numer}): część w procedurze OSS {oss} zł (kurs PIT), "
            "poza JPK i w VIU-DO — wyjaśnione."
        )
    roznica_kursowa = kpir - oss - jpk - zaliczki
    zaliczki_opis = f", rozliczone zaliczki {zaliczki} zł" if f.rozliczeniowa else ""
    wyjasnienia.append(
        f"faktura_sprzedazy_id={faktura_id} w walucie {f.waluta}: KPiR {kpir - oss} zł (kurs PIT), "
        f"JPK {jpk} zł (kurs VAT){zaliczki_opis}, różnica kursowa {roznica_kursowa} zł."
    )
    return kpir - jpk


def uzgodnij(conn: sqlite3.Connection, okres: str) -> RaportUzgodnienia:
    conn.row_factory = sqlite3.Row

    wpisy_kpir = conn.execute(
        "SELECT id, kol9_wartosc_sprzedanych_towarow, kol8_opis, zrodlo_typ, zrodlo_id "
        "FROM kpir_wpis WHERE miesiac = ? ORDER BY lp",
        (okres,),
    ).fetchall()
    suma_kpir = sum((_dec(w["kol9_wartosc_sprzedanych_towarow"]) for w in wpisy_kpir), Decimal("0"))

    # Strona JPK to ewidencja `zbierz` za okres. Wiersz bez kwot K nie wchodzi do pliku (SME), a FP jest poza
    # sumami deklaracji (`DaneOkresuJPK._sprzedaz_w_deklaracji`), więc tu też odpada, ale raport ją nazywa.
    # `z_nadwyzka=False`: uzgodnienie czyta tylko sprzedaż, więc brak deklaracji za poprzedni miesiąc (P_39) go nie dotyczy.
    dane_jpk = jpk_dane.zbierz(conn, okres, z_nadwyzka=False)
    ewidencja = dane_jpk.sprzedaz
    fp_numery = list(dict.fromkeys(w.dowod_sprzedazy for w in ewidencja if w.typ_dokumentu == "FP"))
    wiersze = [w for w in ewidencja if w.kwoty and w.typ_dokumentu != "FP"]
    suma_jpk = sum((_netto_jpk(w) for w in wiersze), Decimal("0"))

    wyjasnienia: list[str] = []
    niewyjasnione: list[str] = []
    suma_wyjasniona = Decimal("0")
    jpk_na_fakture: dict[int, Decimal] = {}
    raporty_kasy: list[WierszSprzedazy] = []
    # Dostawa z odmową nie stoi w ewidencji, a pliku JPK za okres nie da się utworzyć, więc raport nie jest zgodny.
    for odmowa in dane_jpk.odmowy_pozycji:
        _niewyjasniona(wyjasnienia, niewyjasnione, f"poza JPK za {okres}: {odmowa}")
    for w in wiersze:
        netto = _netto_jpk(w)
        # Wiersz ulgi (art. 89a) niesie id faktury tylko dla bramy numeru KSeF; nie wchodzi do sumy per faktura,
        # więc uzgodnienie z KPiR zostaje takie samo jak przed tą zmianą.
        if w.faktura_sprzedazy_id is not None and w.termin_platnosci is None and w.data_zaplaty is None:
            jpk_na_fakture[w.faktura_sprzedazy_id] = jpk_na_fakture.get(w.faktura_sprzedazy_id, Decimal("0")) + netto
        elif w.typ_dokumentu == "RO":
            # Raporty dobowe z kasy idą do puli: KPiR ich nie widzi bez wpisu ręcznego przychodu.
            raporty_kasy.append(w)
        elif w.typ_dokumentu == "WEW":
            suma_wyjasniona -= netto
            wyjasnienia.append(f"dokument wewnętrzny {w.dowod_sprzedazy}: {netto} zł w JPK, poza KPiR — wyjaśnione.")
        elif any(k in w.kwoty for k in _KOLUMNY_IMPORT_USLUG):
            suma_wyjasniona -= netto
            wyjasnienia.append(
                f"import usług {w.dowod_sprzedazy}: {netto} zł w JPK, nie jest przychodem w KPiR — wyjaśnione."
            )
        elif any(k in w.kwoty for k in _KOLUMNY_ART17):
            suma_wyjasniona -= netto
            wyjasnienia.append(
                f"dostawa z art. 17 ust. 1 pkt 5 ustawy o VAT {w.dowod_sprzedazy}: {netto} zł w JPK, "
                "nie jest przychodem w KPiR — wyjaśnione."
            )
        elif any(k in w.kwoty for k in _KOLUMNY_NABYCIA_TOWAROW):
            # WNT i import towarów są w ewidencji sprzedaży tylko jako nabycie (K_23-K_26): nie są przychodem w KPiR
            # i nie wchodzą do `_netto_jpk`, więc nie mają czego uzgadniać.
            wyjasnienia.append(
                f"nabycie {w.dowod_sprzedazy} (WNT albo import towarów): nie jest przychodem w KPiR, "
                "poza sumą JPK — wyjaśnione."
            )
        else:
            _niewyjasniona(
                wyjasnienia,
                niewyjasnione,
                f"wiersz JPK bez faktury {w.dowod_sprzedazy} ({w.typ_dokumentu or 'bez typu'}): {netto} zł "
                "— NIEWYJAŚNIONY.",
            )

    kpir_na_fakture: dict[int, Decimal] = {}
    bez_faktury_kpir = Decimal("0")
    if fp_numery:
        wyjasnienia.append(
            f"faktury do paragonu FP w okresie ({', '.join(fp_numery)}): sprzedaż już w raporcie kasy RO, "
            "poza sumą JPK i poza dopasowaniem do KPiR."
        )

    for w in wpisy_kpir:
        kwota = _dec(w["kol9_wartosc_sprzedanych_towarow"])
        if kwota == Decimal("0"):
            continue
        if w["zrodlo_typ"] != "faktura_sprzedazy":
            wyjasnienia.append(
                f"kpir_wpis id={w['id']} ({w['kol8_opis']}): {kwota} zł, "
                f"zrodlo_typ={w['zrodlo_typ']!r} — nie podlega VAT, pominięte w JPK."
            )
            suma_wyjasniona += kwota
            continue
        faktura_id = w["zrodlo_id"]
        if faktura_id is None:
            # Przychód bez faktury: zestawiany z raportami kasy w puli niżej.
            bez_faktury_kpir += kwota
            continue
        kpir_na_fakture[faktura_id] = kpir_na_fakture.get(faktura_id, Decimal("0")) + kwota

    suma_kasy = sum((_netto_jpk(w) for w in raporty_kasy), Decimal("0"))
    if bez_faktury_kpir != Decimal("0") or raporty_kasy:
        dowody = ", ".join(w.dowod_sprzedazy for w in raporty_kasy) or "brak"
        wyjasnienia.append(f"raporty kasy RO w okresie: {suma_kasy} zł netto w JPK ({dowody}).")
        roznica_puli = bez_faktury_kpir - suma_kasy
        if roznica_puli == Decimal("0"):
            wyjasnienia.append(
                f"przychód bez faktury w KPiR {bez_faktury_kpir} zł zgodny z raportami kasy."
            )
        else:
            # Pula nie jest dopasowana po pozycjach, więc jej różnica zostaje w sumie niewyjaśnionej.
            _niewyjasniona(
                wyjasnienia,
                niewyjasnione,
                f"przychód bez faktury w KPiR {bez_faktury_kpir} zł, raporty kasy {suma_kasy} zł: "
                f"różnica puli {roznica_puli} zł — NIEWYJAŚNIONA.",
            )

    wywoz: dict[str, set[int]] = {}
    for faktura_id in sorted(kpir_na_fakture.keys() | jpk_na_fakture.keys()):
        f = _faktura(conn, faktura_id)
        kpir = kpir_na_fakture.get(faktura_id)
        jpk = jpk_na_fakture.get(faktura_id)
        if f is None:
            _niewyjasniona(
                wyjasnienia, niewyjasnione, f"faktura_sprzedazy_id={faktura_id}: nie ma jej w bazie — NIEWYJAŚNIONA."
            )
            continue
        if jpk is None:
            assert kpir is not None
            suma_wyjasniona += _wyjasnij_tylko_kpir(
                conn, faktura_id, f, kpir, okres, wyjasnienia, niewyjasnione, wywoz
            )
        elif kpir is None:
            suma_wyjasniona += _wyjasnij_tylko_jpk(conn, faktura_id, f, jpk, okres, wyjasnienia, niewyjasnione)
        else:
            suma_wyjasniona += _wyjasnij_obie(
                conn, faktura_id, f, kpir, jpk, okres, wyjasnienia, niewyjasnione
            )


    roznica = suma_kpir - suma_jpk
    roznica_niewyjasniona = roznica - suma_wyjasniona

    return RaportUzgodnienia(
        okres=okres,
        suma_kpir_kol9=suma_kpir,
        suma_jpk_netto_sprzedaz=suma_jpk,
        wyjasnienia=tuple(wyjasnienia),
        roznica_niewyjasniona=roznica_niewyjasniona,
        niewyjasnione=tuple(niewyjasnione),
    )
