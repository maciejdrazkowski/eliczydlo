"""Uzgodnienie KPIR <-> JPK_V7M — zadanie Stały test
antyrozjazdowy: suma netto sprzedaży w
JPK_V7M za okres MUSI się zgadzać z sumą kolumny 9 KPIR za ten sam
okres, z tolerancją na tytuły niepodlegające VAT (dowody wewnętrzne,
`zrodlo_typ != 'faktura_sprzedazy'`, oraz faktury sprzedaży jeszcze
NIEZASILONE do rejestru VAT — obie kategorie wypisane jawnie, nie
ukryte w samej liczbie różnicy).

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


def uzgodnij(conn: sqlite3.Connection, okres: str) -> RaportUzgodnienia:
    conn.row_factory = sqlite3.Row

    wpisy_kpir = conn.execute(
        "SELECT id, kol9_wartosc_sprzedanych_towarow, kol8_opis, zrodlo_typ, zrodlo_id "
        "FROM kpir_wpis WHERE miesiac = ? ORDER BY lp",
        (okres,),
    ).fetchall()
    suma_kpir = sum((_dec(w["kol9_wartosc_sprzedanych_towarow"]) for w in wpisy_kpir), Decimal("0"))

    faktury_w_rejestrze = {
        r["faktura_sprzedazy_id"]: _dec(r["k_10"]) + _dec(r["k_13"]) + _dec(r["k_15"])
        + _dec(r["k_17"]) + _dec(r["k_19"])
        for r in conn.execute(
            "SELECT faktura_sprzedazy_id, k_10, k_13, k_15, k_17, k_19 "
            "FROM rejestr_vat_sprzedaz WHERE okres = ?",
            (okres,),
        ).fetchall()
    }
    suma_jpk = sum(faktury_w_rejestrze.values(), Decimal("0"))

    wyjasnienia: list[str] = []
    suma_wyjasniona = Decimal("0")
    faktury_dopasowane: set[int] = set()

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
        if faktura_id not in faktury_w_rejestrze:
            wyjasnienia.append(
                f"kpir_wpis id={w['id']} ({w['kol8_opis']}): {kwota} zł, faktura_sprzedazy_id="
                f"{faktura_id} — BRAK w rejestrze VAT za ten okres (zasil: rejestr_vat.zasilanie_sprzedaz)."
            )
            continue
        faktury_dopasowane.add(faktura_id)

    for faktura_id, kwota in faktury_w_rejestrze.items():
        if faktura_id not in faktury_dopasowane:
            wyjasnienia.append(
                f"rejestr_vat_sprzedaz faktura_sprzedazy_id={faktura_id}: {kwota} zł — "
                "BRAK odpowiadającego wpisu KPIR (kol.9) za ten okres."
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
