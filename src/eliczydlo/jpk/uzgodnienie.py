"""Uzgodnienie KPIR <-> JPK_V7M — zadanie Stały test
antyrozjazdowy: suma netto sprzedaży w
JPK_V7M za okres MUSI się zgadzać z sumą kolumny 9 KPIR za ten sam
okres, z tolerancją na tytuły niepodlegające VAT (dowody wewnętrzne,
`zrodlo_typ != 'faktura_sprzedazy'`, oraz faktury sprzedaży jeszcze
NIEZASILONE do rejestru VAT — obie kategorie wypisane jawnie, nie
ukryte w samej liczbie różnicy).

Po stronie JPK wchodzą też raporty kasy (RO), a po stronie KPiR przychód bez faktury
(`zrodlo_id` pusty), bo jedno i drugie nie ma wiersza faktury. Zaliczki (ZAL) są w JPK
w miesiącu wystawienia, a w KPiR dopiero jako pełne netto zamówienia w fakturze ROZ.

`jpk` jest czystym konsumentem — ten moduł tylko czyta
`kpir_wpis` i `rejestr_vat_sprzedaz`, niczego nie zapisuje."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from decimal import Decimal


@dataclass(frozen=True)
class RaportUzgodnienia:
    okres: str
    suma_kpir_kol9: Decimal
    suma_jpk_netto_sprzedaz: Decimal
    wyjasnienia: tuple[str, ...]
    roznica_niewyjasniona: Decimal

    @property
    def zgodne(self) -> bool:
        return self.roznica_niewyjasniona == Decimal("0")

    def tekst_raportu(self) -> str:
        wiersze = [
            f"Uzgodnienie KPIR <-> JPK_V7M za okres {self.okres}",
            f"  suma KPIR kol.9 (Wartość sprzedanych towarów i usług): {self.suma_kpir_kol9} zł",
            f"  suma JPK_V7M netto sprzedaży (P_10+P_13+P_15+P_17+P_19): {self.suma_jpk_netto_sprzedaz} zł",
        ]
        if not self.wyjasnienia:
            wiersze.append("  (brak pozycji wymagających wyjaśnienia)")
        else:
            wiersze.append("  wyjaśnienia pozycji:")
            wiersze.extend(f"    - {w}" for w in self.wyjasnienia)
        if self.zgodne:
            wiersze.append("  WYNIK: zero niewyjaśnionych rozbieżności.")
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


@dataclass(frozen=True)
class _FakturaRejestru:
    numer: str
    podstawa: Decimal
    waluta: str
    pit: Decimal
    #: Wiersz bez ani jednej kwoty K to sprzedaż zwolniona SME: poza JPK, ale w KPiR.
    bez_kwot: bool
    #: ZAL albo korekta ZAL (FK wskazująca ZAL): zaliczka nie jest przychodem w KPiR.
    zaliczkowa: bool
    #: ROZ: KPiR ma pełne netto zamówienia, a rejestr resztę po odjęciu zaliczek.
    rozliczeniowa: bool


def _podstawa(wiersz: sqlite3.Row) -> Decimal:
    return sum((_dec(wiersz[k]) for k in _KOLUMNY_PODSTAWY), Decimal("0"))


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
        "SELECT numer, data_wystawienia, data_wykonania, waluta FROM faktura_sprzedazy WHERE id = ?",
        (faktura_id,),
    ).fetchone()
    if faktura["waluta"] != "PLN":
        return None
    if kwota_z_kpir:
        for w in conn.execute(
            "SELECT okres AS okres_inny, k_10, k_11, k_13, k_15, k_17, k_19, k_21, k_22 "
            "FROM rejestr_vat_sprzedaz WHERE faktura_sprzedazy_id = ? AND okres != ?",
            (faktura_id, okres),
        ).fetchall():
            if _podstawa(w) == kwota:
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
    wykonana = faktura["data_wykonania"] or faktura["data_wystawienia"]
    return (
        f"faktura {faktura['numer']} (wystawiona {faktura['data_wystawienia']}, wykonana {wykonana}): "
        f"przesunięcie okresu, KPiR za {kpir}, rejestr VAT za {rejestr} — wyjaśnione."
    )


def uzgodnij(conn: sqlite3.Connection, okres: str) -> RaportUzgodnienia:
    conn.row_factory = sqlite3.Row

    wpisy_kpir = conn.execute(
        "SELECT id, kol9_wartosc_sprzedanych_towarow, kol8_opis, zrodlo_typ, zrodlo_id "
        "FROM kpir_wpis WHERE miesiac = ? ORDER BY lp",
        (okres,),
    ).fetchall()
    suma_kpir = sum((_dec(w["kol9_wartosc_sprzedanych_towarow"]) for w in wpisy_kpir), Decimal("0"))

    faktury_w_rejestrze: dict[int, _FakturaRejestru] = {}
    for r in conn.execute(
        "SELECT r.faktura_sprzedazy_id, r.k_10, r.k_11, r.k_13, r.k_15, r.k_17, r.k_19, "
        "r.k_21, r.k_22, f.numer, f.seria, kor.seria AS seria_korygowanej, f.waluta, f.netto_pln_kpir "
        "FROM rejestr_vat_sprzedaz AS r "
        "JOIN faktura_sprzedazy AS f ON f.id = r.faktura_sprzedazy_id "
        "LEFT JOIN faktura_sprzedazy AS kor ON kor.id = f.koryguje_fakture_id "
        "WHERE r.okres = ?",
        (okres,),
    ).fetchall():
        faktury_w_rejestrze[r["faktura_sprzedazy_id"]] = _FakturaRejestru(
            numer=r["numer"],
            podstawa=_podstawa(r),
            waluta=r["waluta"],
            pit=_dec(r["netto_pln_kpir"]),
            bez_kwot=all(r[k] is None for k in _KOLUMNY_PODSTAWY),
            zaliczkowa=r["seria"] == "ZAL" or (r["seria"] == "FK" and r["seria_korygowanej"] == "ZAL"),
            rozliczeniowa=r["seria"] == "ROZ",
        )

    # Raporty dobowe z kasy (RO, rejestr_vat/raport_kasy.py) są sprzedażą w JPK bez faktury, więc
    # wchodzą do sumy JPK wg netto, a KPiR ich nie widzi bez wpisu ręcznego przychodu.
    raporty_kasy = conn.execute(
        "SELECT dowod_sprzedazy, netto FROM rejestr_vat_raport_kasy WHERE okres = ? ORDER BY id",
        (okres,),
    ).fetchall()
    suma_kasy = sum((_dec(w["netto"]) for w in raporty_kasy), Decimal("0"))
    suma_jpk = sum((f.podstawa for f in faktury_w_rejestrze.values()), Decimal("0")) + suma_kasy

    wyjasnienia: list[str] = []
    suma_wyjasniona = Decimal("0")
    faktury_dopasowane: set[int] = set()
    kpir_na_fakture: dict[int, Decimal] = {}
    bez_faktury_kpir = Decimal("0")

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
        if faktura_id not in faktury_w_rejestrze:
            przesuniecie = _przesuniecie_okresu(conn, faktura_id, okres, kwota, kwota_z_kpir=True)
            if przesuniecie is not None:
                suma_wyjasniona += kwota
                wyjasnienia.append(przesuniecie)
                continue
            wyjasnienia.append(
                f"kpir_wpis id={w['id']} ({w['kol8_opis']}): {kwota} zł, faktura_sprzedazy_id="
                f"{faktura_id} — BRAK w rejestrze VAT za ten okres (zasil: rejestr_vat.zasilanie_sprzedaz)."
            )
            continue
        kpir_na_fakture[faktura_id] = kpir_na_fakture.get(faktura_id, Decimal("0")) + kwota
        faktury_dopasowane.add(faktura_id)

    if bez_faktury_kpir != Decimal("0") or raporty_kasy:
        dowody = ", ".join(w["dowod_sprzedazy"] for w in raporty_kasy) or "brak"
        wyjasnienia.append(f"raporty kasy RO w okresie: {suma_kasy} zł netto w JPK ({dowody}).")
        roznica_puli = bez_faktury_kpir - suma_kasy
        if roznica_puli == Decimal("0"):
            wyjasnienia.append(
                f"przychód bez faktury w KPiR {bez_faktury_kpir} zł zgodny z raportami kasy."
            )
        else:
            # Pula nie jest dopasowana po pozycjach, więc jej różnica zostaje w sumie niewyjaśnionej.
            wyjasnienia.append(
                f"przychód bez faktury w KPiR {bez_faktury_kpir} zł, raporty kasy {suma_kasy} zł: "
                f"różnica puli {roznica_puli} zł — NIEWYJAŚNIONA."
            )

    for faktura_id, f in faktury_w_rejestrze.items():
        if faktura_id not in faktury_dopasowane:
            if f.zaliczkowa:
                suma_wyjasniona -= f.podstawa
                wyjasnienia.append(
                    f"faktura_sprzedazy_id={faktura_id} ({f.numer}, zaliczka): {f.podstawa} zł w JPK, bez wpisu "
                    "KPiR — zaliczka nie jest przychodem (art. 14 ust. 3 pkt 1 ustawy o PIT), przychód wejdzie "
                    "z fakturą rozliczeniową ROZ."
                )
                continue
            przesuniecie = _przesuniecie_okresu(conn, faktura_id, okres, f.podstawa, kwota_z_kpir=False)
            if przesuniecie is not None:
                suma_wyjasniona -= f.podstawa
                wyjasnienia.append(przesuniecie)
                continue
            wyjasnienia.append(
                f"rejestr_vat_sprzedaz faktura_sprzedazy_id={faktura_id}: {f.podstawa} zł — "
                "BRAK odpowiadającego wpisu KPIR (kol.9) za ten okres."
            )
            continue
        kpir = kpir_na_fakture[faktura_id]
        # ROZ: KPiR ma pełne netto zamówienia, rejestr resztę. Różnica to zaliczki rozliczone tą fakturą.
        zaliczki = _podstawa_zaliczek(conn, faktura_id) if f.rozliczeniowa else Decimal("0")
        if f.bez_kwot:
            # Wiersz bez kwot K wyjaśnia się tylko, gdy KPiR ma kwotę faktury (netto w złotych). Inna kwota
            # w KPiR to błąd zapisu i zostaje niewyjaśniona, jak przy walucie.
            if kpir != f.pit:
                wyjasnienia.append(
                    f"faktura_sprzedazy_id={faktura_id} (SME, bez kwot w JPK): KPiR {kpir} zł nie zgadza się "
                    f"z kwotą faktury ({f.pit} zł) — różnica NIEWYJAŚNIONA."
                )
                continue
            suma_wyjasniona += kpir
            wyjasnienia.append(
                f"faktura_sprzedazy_id={faktura_id}: KPiR {kpir} zł, bez kwot w JPK (zwolnienie SME poza "
                "K_10, K_11 i K_21, art. 86 ust. 8 pkt 1 ustawy o VAT) — wyjaśnione."
            )
            continue
        if f.waluta == "PLN":
            if f.rozliczeniowa:
                if kpir - f.podstawa == zaliczki:
                    suma_wyjasniona += zaliczki
                    wyjasnienia.append(
                        f"faktura_sprzedazy_id={faktura_id} ({f.numer}, rozliczenie): KPiR {kpir} zł = JPK "
                        f"{f.podstawa} zł + rozliczone zaliczki {zaliczki} zł — wyjaśnione."
                    )
                else:
                    wyjasnienia.append(
                        f"faktura_sprzedazy_id={faktura_id} ({f.numer}, rozliczenie): KPiR {kpir} zł, JPK "
                        f"{f.podstawa} zł, rozliczone zaliczki {zaliczki} zł — różnica NIEWYJAŚNIONA."
                    )
            continue
        # Faktura w walucie obcej: KPiR liczy przychód po kursie PIT (art. 11a ust. 1 ustawy
        # o PIT), rejestr po kursie VAT (art. 31a ust. 1 i 2 ustawy o VAT). Różnica to skutek
        # dwóch kursów, ale tylko wtedy, gdy KPiR ma kwotę z kursu PIT zapisanego na fakturze.
        # Inna kwota w KPiR to błąd zapisu i zostaje niewyjaśniona.
        if kpir != f.pit:
            wyjasnienia.append(
                f"faktura_sprzedazy_id={faktura_id} w walucie {f.waluta}: KPiR {kpir} zł nie zgadza "
                f"się z kursem PIT z faktury ({f.pit} zł) — różnica NIEWYJAŚNIONA."
            )
            continue
        roznica_kursowa = kpir - f.podstawa - zaliczki
        suma_wyjasniona += kpir - f.podstawa
        zaliczki_opis = f", rozliczone zaliczki {zaliczki} zł" if f.rozliczeniowa else ""
        wyjasnienia.append(
            f"faktura_sprzedazy_id={faktura_id} w walucie {f.waluta}: KPiR {kpir} zł (kurs PIT), "
            f"JPK {f.podstawa} zł (kurs VAT){zaliczki_opis}, różnica kursowa {roznica_kursowa} zł."
        )

    roznica = suma_kpir - suma_jpk
    roznica_niewyjasniona = roznica - suma_wyjasniona

    return RaportUzgodnienia(
        okres=okres,
        suma_kpir_kol9=suma_kpir,
        suma_jpk_netto_sprzedaz=suma_jpk,
        wyjasnienia=tuple(wyjasnienia),
        roznica_niewyjasniona=roznica_niewyjasniona,
    )
