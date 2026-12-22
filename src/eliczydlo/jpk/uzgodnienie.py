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


#: Kolumny sprzedaży z rejestru, które składają się na P_37 (JPK_V7M): K_11 zawiera np II,
#: a K_12 jest jego częścią, więc K_12 celowo nie wchodzi do podstawy.
_KOLUMNY_PODSTAWY = ("k_10", "k_11", "k_13", "k_15", "k_17", "k_19", "k_21", "k_22")


def uzgodnij(conn: sqlite3.Connection, okres: str) -> RaportUzgodnienia:
    conn.row_factory = sqlite3.Row

    wpisy_kpir = conn.execute(
        "SELECT id, kol9_wartosc_sprzedanych_towarow, kol8_opis, zrodlo_typ, zrodlo_id "
        "FROM kpir_wpis WHERE miesiac = ? ORDER BY lp",
        (okres,),
    ).fetchall()
    suma_kpir = sum((_dec(w["kol9_wartosc_sprzedanych_towarow"]) for w in wpisy_kpir), Decimal("0"))

    faktury_w_rejestrze: dict[int, tuple[Decimal, str, Decimal, bool]] = {}
    for r in conn.execute(
        "SELECT r.faktura_sprzedazy_id, r.k_10, r.k_11, r.k_13, r.k_15, r.k_17, r.k_19, "
        "r.k_21, r.k_22, f.waluta, f.netto_pln_kpir "
        "FROM rejestr_vat_sprzedaz AS r "
        "JOIN faktura_sprzedazy AS f ON f.id = r.faktura_sprzedazy_id "
        "WHERE r.okres = ?",
        (okres,),
    ).fetchall():
        podstawa = sum((_dec(r[k]) for k in _KOLUMNY_PODSTAWY), Decimal("0"))
        # Wiersz bez ani jednej kwoty K to sprzedaż zwolniona SME: poza JPK, ale w KPiR.
        bez_kwot = all(r[k] is None for k in _KOLUMNY_PODSTAWY)
        faktury_w_rejestrze[r["faktura_sprzedazy_id"]] = (
            podstawa, r["waluta"], _dec(r["netto_pln_kpir"]), bez_kwot,
        )
    suma_jpk = sum((p for p, _, _, _ in faktury_w_rejestrze.values()), Decimal("0"))

    wyjasnienia: list[str] = []
    suma_wyjasniona = Decimal("0")
    faktury_dopasowane: set[int] = set()
    kpir_na_fakture: dict[int, Decimal] = {}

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
        kpir_na_fakture[faktura_id] = kpir_na_fakture.get(faktura_id, Decimal("0")) + kwota
        faktury_dopasowane.add(faktura_id)

    for faktura_id, (podstawa, waluta, pit, bez_kwot) in faktury_w_rejestrze.items():
        if faktura_id not in faktury_dopasowane:
            wyjasnienia.append(
                f"rejestr_vat_sprzedaz faktura_sprzedazy_id={faktura_id}: {podstawa} zł — "
                "BRAK odpowiadającego wpisu KPIR (kol.9) za ten okres."
            )
            continue
        if bez_kwot:
            # Wiersz bez kwot K wyjaśnia się tylko, gdy KPiR ma kwotę faktury (netto w złotych). Inna kwota
            # w KPiR to błąd zapisu i zostaje niewyjaśniona, jak przy walucie.
            kpir = kpir_na_fakture[faktura_id]
            if kpir != pit:
                wyjasnienia.append(
                    f"faktura_sprzedazy_id={faktura_id} (SME, bez kwot w JPK): KPiR {kpir} zł nie zgadza się "
                    f"z kwotą faktury ({pit} zł) — różnica NIEWYJAŚNIONA."
                )
                continue
            suma_wyjasniona += kpir
            wyjasnienia.append(
                f"faktura_sprzedazy_id={faktura_id}: KPiR {kpir} zł, bez kwot w JPK (zwolnienie SME poza "
                "K_10, K_11 i K_21, art. 86 ust. 8 pkt 1 ustawy o VAT) — wyjaśnione."
            )
            continue
        if waluta == "PLN":
            continue
        # Faktura w walucie obcej: KPiR liczy przychód po kursie PIT (art. 11a ust. 1 ustawy
        # o PIT), rejestr po kursie VAT (art. 31a ust. 1 i 2 ustawy o VAT). Różnica to skutek
        # dwóch kursów, ale tylko wtedy, gdy KPiR ma kwotę z kursu PIT zapisanego na fakturze.
        # Inna kwota w KPiR to błąd zapisu i zostaje niewyjaśniona.
        kpir = kpir_na_fakture[faktura_id]
        if kpir != pit:
            wyjasnienia.append(
                f"faktura_sprzedazy_id={faktura_id} w walucie {waluta}: KPiR {kpir} zł nie zgadza "
                f"się z kursem PIT z faktury ({pit} zł) — różnica NIEWYJAŚNIONA."
            )
            continue
        roznica_kursowa = kpir - podstawa
        suma_wyjasniona += roznica_kursowa
        wyjasnienia.append(
            f"faktura_sprzedazy_id={faktura_id} w walucie {waluta}: KPiR {kpir} zł (kurs PIT), "
            f"JPK {podstawa} zł (kurs VAT), różnica kursowa {roznica_kursowa} zł."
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
