"""Generator XML JPK_PKPIR(3).

Ten sam wzorzec co `jpk.v7m`: drzewo `lxml.etree`, `data_
wytworzenia` WSTRZYKIWANA parametrem (nigdy zegar wewnątrz generatora),
walidacja wobec prawdziwej schemy przez `core.xsd.WalidatorXSD` w
`generuj` — XML niewalidujący się nigdy nie wychodzi z programu.
Determinizm: dwa wywołania z tym samym `DaneRokuPKPIR`
i tym samym `data_wytworzenia` dają bajt w bajt ten sam XML (kolejność
wierszy = `ORDER BY lp` z `zbierz`, samo `lp` jest deterministyczne —
kolejność zapisu do księgi).

`jpk` jest CZYSTYM KONSUMENTEM (zależy od: core, rejestr_vat, kpir
(odczyt), kontrahenci (odczyt), podatki.profil (odczyt)) — `zbierz`
czyta `kpir_wpis` bezpośrednio (ten sam wzorzec co `jpk.dane.zbierz` dla
`rejestr_vat_*`: SQL wprost, bez importu modułu jako "źródła danych",
tylko odczyt jego tabeli) i woła WYŁĄCZNIE funkcje odczytowe
`kpir.zamkniecie_roku` (`dochod_roczny`, `suma_kosztow_rok`,
`wartosc_remanentu`) — nigdy nie księguje ani nie zamyka roku
samodzielnie. Dzięki temu P_4 (dochód) w tym pliku i dochód roczny w
`podatki.pit36l_roczny` pochodzą z JEDNEGO wspólnego źródła prawdy
(`kpir.zamkniecie_roku.dochod_roczny`). Analogicznie `zbierz` woła
WYŁĄCZNIE `kontrahenci.cache.pobierz` (odczyt cache adresów) — nigdy
`kontrahenci.cache.zapisz` (ten zapisuje wyłącznie CLI `kontrahenci
sprawdz`, patrz p.2 niżej).

`podatki.profil` jest na liście, bo `KodUrzedu` w nagłówku MUSI znać stan
podatnika w czasie, którego bez `podatki.profil.kod_urzedu_dla_okresu`
nie da się rozstrzygnąć — patrz `generuj` niżej i docstring tamtej
funkcji (reguła dwupoziomowa art. 18/18a Ordynacji podatkowej).

ROZBIEŻNOŚCI SCHEMY Z MODELEM KSIĘGI (ustalone czytaniem wprost
`eliczydlo/core/schematy_xsd/JPK_PKPiR(3).xsd`, tak samo jak w `jpk/v7m.py`):

1. Numeracja kolumn K_xx w tej schemie to STARA numeracja 17-kolumnowa
   (sprzed Dz.U. 2025 poz. 1299 — schema pochodzi z 2024-10-30, przed
   wejściem w życie nowego wzoru 01.01.2026), NIE nowa 19-kolumnowa,
   której używa `kpir.kolumny`/`kpir_wpis` w tym programie. Mapowanie
   (zweryfikowane wprost adnotacjami `xsd:documentation` w schemie,
   krzyżowo z tabelą "Nr 2026 -> Nr w starym wzorze"):

       K_1=kol.1(Lp) K_2=kol.2(data) K_3A=kol.4(inny nr dowodu)
       K_3B=kol.3(nr KSeF) K_4A/K_4B=rozbicie kol.5(id.podatkowy+kraj)
       K_5A=kol.6(nazwa) K_5B=kol.7(adres) K_6=kol.8(opis)
       K_7=kol.9 K_8=kol.10 K_9=kol.11(=K_7+K_8, zgodne)
       K_10=kol.12 K_11=kol.13 K_12=kol.14 K_13=kol.15
       K_14=kol.16 (dokumentacja schemy: "razem wydatki (12+13)" — to
       jest OLD kol.12+13 = NOWE kol.14+15, więc K_14 = kol.16 dokładnie
       zgodnie z regułą `kpir.kolumny.waliduj_razem_wydatki`: PUŁAPKA
       nowego wzoru i stara definicja K_14 w tej schemie to TEN SAM
       wzór, tylko innymi numerami — potwierdzenie, że reguła kol.16
       jest poprawna, nie coś do korygowania)
       K_15=kol.17(wolna) K_16A/K_16B=kol.18(koszty B+R, bez opisu
       osobno w naszym modelu) K_17=kol.19(uwagi)

2. K_3A ("Nr dowodu księgowego"), K_5A ("Kontrahent - imię i nazwisko")
   i K_5B ("Kontrahent - adres") są WYMAGANE przez schemę (brak
   `minOccurs="0"`, a typ `TZnakowyJPK` ma `minLength="1"` — pusty
   element też nie przejdzie), ale `kpir.model`/`kpir.srodki_trwale`
   zostawiają `kol4_nr_dowodu` puste, gdy wpis nie niesie dowodu (ten
   sam model podaje dowód przy ręcznym przychodzie, a zaksięgowana
   faktura zakupu ma swój), a `kol6_nazwa`/`kol7_adres` puste ZAWSZE, gdy
   kontrahent jest identyfikowany przez NIP w kol.5 (reguła 5-7,
   `kpir.kolumny.waliduj_regule_5_do_7` — potwierdzone
   wprost w załączniku do Dz.U. 2025 poz. 1299: "jeśli wpiszesz
   identyfikator podatkowy w kolumnie 5, kolumn 6 i 7 nie wypełniasz").
   Obie reguły są słuszne OSOBNO; konflikt powstaje na styku modelu
   KPIR (nowy wzór 19-kolumnowy 2026) i tej konkretnej wersji schemy
   XSD (`JPK_PKPiR(3)` v1-0, 30.10.2024 — sprzed rozporządzenia).
   Sprawdzone WPROST w schemie: `PKPIRWiersz` nie ma `xsd:choice`
   między identyfikacją po NIP a identyfikacją po nazwie/adresie —
   jedyny `xsd:choice` w tym pliku (OsobaFizyczna/OsobaNiefizyczna)
   dotyczy `Podmiot1` (tożsamość składającego), nie kontrahenta w
   wierszu księgi.

   WERYFIKACJA ("łańcuch zastępczy w K_5B"): sprawdzono `https://www.gov.pl/web/kas/struktury-jpk-w-
   podatkach-dochodowych` i `https://www.podatki.gov.pl/jednolity-plik-
   kontrolny/jpk_pd/pliki-do-pobrania` — MF nadal publikuje wyłącznie
   `JPK_PKPIR(3) v1-0` (ten sam plik `/attachment/70b78fa0-9183-400d-
   a967-eeacdcb87e57`, ta sama data, ten sam rozmiar), zero komunikatu o
   nowym wariancie dostosowanym do Dz.U. 2025 poz. 1299. Ten sam
   problem potwierdzony niezależnie w branży (Comarch ERP Optima,
   baza wiedzy: "W pliku JPK_PKPIR nazwa oraz adres kontrahenta są
   obowiązkowe" nawet przy zbiorczym księgowaniu) — ich rekomendacja to
   wpisanie zastępczych danych (np. dane własnej firmy). Program w tym
   repo tego NIE robi: K_3A dostaje UCZCIWY fallback (realne
   dane z księgi — numer wewnętrzny), K_5A bierze nazwę z cache albo z configu, a K_5B nie ma
   ŻADNEGO realnego źródła danych w `kpir_wpis` dzisiaj (kolumna
   `kol7_adres` istnieje od migracji `0003_kpir.sql`, ale nic jej nie
   zapisuje — `kpir.model.zaksieguj_fakture_zakupu`/`zaksieguj_przychod`
   wstawiają tam `NULL` na stałe, zgodnie ze słuszną regułą 5-7).
   Wstawienie w to pole zdania opisującego usterkę programu
   ("adres nieskładowany w module kpir...") było błędem — pole trafia
   do deklaracji składanej do urzędu, nie do logu diagnostycznego.
   USTALENIE: `_kontrahent_adres` nie wstawia niczego zastępczego i bez
   źródła adresu podnosi `jpk.brak_adresu_kontrahenta`.

   DECYZJA PROJEKTOWA: adres K_5B pochodzi z DWÓCH
   źródeł zależnie od tego, czy wiersz ma kontrahenta (kol.5 = NIP):

   - wiersz Z kontrahentem: adres z `kontrahenci.cache` (moduł
     `kontrahenci`, zasilany z białej listy VAT przez
     CLI `kontrahenci sprawdz {nip}`) — nowa zależność `jpk ->
     kontrahenci`, WYŁĄCZNIE do odczytu (`_ustal_adres` niżej woła
     tylko `kontrahenci.cache.pobierz`). Brak wpisu w cache dla danego
     NIP-u nadal podnosi `jpk.brak_adresu_kontrahenta` — program nie
     zgaduje adresu, tylko wskazuje, którego NIP-u brakuje i jak go
     uzupełnić.
   - wiersz BEZ kontrahenta (remanent, odpis amortyzacyjny, koszty
     B+R — kol.5 puste): adres własnej firmy z `config.toml [firma]
     adres` (`Konfiguracja.firma_adres`) — uzasadnienie:
     przy tych zdarzeniach podmiotem jest sam podatnik, więc pole
     opisuje rzeczywistość, nie fikcję. Puste `[firma] adres` podnosi
     `KonfiguracjaError`, nie wstawia domyślnika.

   `kpir_wpis.kol7_adres` pozostaje NIETKNIĘTE przez tę decyzję — adres
   jest ustalany wyłącznie w `zbierz`, na poziomie generowania XML,
   nigdy zapisywany z powrotem do księgi (reguła 5-7 dla papierowej
   KPIR zostaje w mocy)."""

from __future__ import annotations

from eliczydlo.bledy import KpirError, VatJpkError
import sqlite3
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

from lxml import etree

from eliczydlo.core import zegar
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.xsd import WalidatorXSD
from eliczydlo.jpk import do_bajtow
from eliczydlo.kontrahenci import cache as kontrahenci_cache
from eliczydlo.kpir import remanent_miesieczny as kpir_remanent_miesieczny
from eliczydlo.kpir import model as kpir_model
from eliczydlo.kpir import zamkniecie_roku as kpir_zamkniecie_roku
from eliczydlo.podatki import profil as podatki_profil
from eliczydlo.rejestr_vat.import_uslug import BEZ_NUMERU, klasyfikuj_dostawce, kol5_bez_numeru

#: targetNamespace `JPK_PKPiR(3).xsd` — INNY niż `JPK_V7M(3)_schemat.xsd`
#: (v7m: "http://crd.gov.pl/wzor/2025/12/19/14090/"). Nie kopiować stałej
#: z `jpk/v7m.py`.
_NS_MAIN = "http://jpk.mf.gov.pl/wzor/2024/10/30/10302/"

#: `etd:TIdentyfikatorOsobyFizycznej2` w TEJ schemie importowany jest z
#: wersji `.../2022/01/05/eD/DefinicjeTypy/` — INNA data niż w `jpk/v7m.py`
#: (2022/09/13). Zweryfikowane wprost z nagłówka `JPK_PKPiR(3).xsd`
#: (`xmlns:etd=`) — każda schema JPK pinuje swoją własną wersję typów
#: dziedzinowych, nie ma jednego wspólnego `etd` dla wszystkich JPK.
_NS_ETD = "http://crd.gov.pl/xml/schematy/dziedzinowe/mf/2022/01/05/eD/DefinicjeTypy/"

_ZERO = Decimal("0")


def _dec(wartosc: object) -> Decimal:
    if wartosc is None:
        return _ZERO
    return wartosc if isinstance(wartosc, Decimal) else Decimal(str(wartosc))


@dataclass(frozen=True)
class WierszPKPIR:
    lp: int
    rok: int
    data_zdarzenia: str
    kol3_nr_ksef: str | None
    kol4_nr_dowodu: str | None
    kol5_id_podatkowy_kraj: str | None
    kol6_nazwa: str | None
    kol7_adres: str | None
    kol8_opis: str
    kol9: Decimal
    kol10: Decimal
    kol11: Decimal
    kol12: Decimal
    kol13: Decimal
    kol14: Decimal
    kol15: Decimal
    kol16: Decimal
    kol17_wolna: Decimal | None
    kol18_koszty_br: Decimal
    kol19_uwagi: str | None


@dataclass(frozen=True)
class DaneRokuPKPIR:
    rok: int
    wiersze: tuple[WierszPKPIR, ...]
    remanent_poczatkowy: Decimal
    remanent_koncowy: Decimal
    koszty_razem: Decimal  # P_3 = koszty uzyskania wg objaśnienia 22 pkt 2 (spisy i wynagrodzenia w naturze)
    dochod: Decimal  # P_4 = kpir.zamkniecie_roku.dochod_roczny
    # PKPIRSpis: spisy z natury miesięczne roku (data, wartość). Nie wchodzą do P_2 ani do kosztów.
    spisy_miesieczne: tuple[tuple[date, Decimal], ...] = ()


class BrakDanychKontrahenta(VatJpkError):
    """Wiersz KPiR bez danych kontrahenta, których program nie zgaduje. `wskazowka` to czynność, która usuwa brak,
    a `klucz` grupuje wiersze z tym samym brakiem (ten sam NIP albo ta sama faktura). `zbierz` zgłasza wszystkie
    braki jednym błędem, zamiast przerywać na pierwszym wierszu."""

    def __init__(self, *, lp: int, rok: int, opis: str, wskazowka: str, klucz: str, kod: str) -> None:
        super().__init__(f"Wiersz lp={lp} (rok {rok}): {opis}. {wskazowka}", kod=kod)
        self.lp = lp
        self.opis = opis
        self.wskazowka = wskazowka
        self.klucz = klucz


def _wskazowka_nip(nip: str) -> str:
    return (
        f"uzupełnij `kontrahenci sprawdz {nip}`; gdy wykaz MF nie zwraca adresu, dodaj kontrahenta ręcznie: "
        f"`python -m eliczydlo kontrahenci dodaj --nip {nip} --nazwa \"NAZWA\" --adres \"ADRES\"` "
        "albo przyciskiem „Dodaj kontrahenta…” na ekranie Kontrahenci"
    )


def _komunikat_brakow_kontrahentow(braki: list[BrakDanychKontrahenta]) -> str:
    grupy: dict[str, list[BrakDanychKontrahenta]] = {}
    for brak in braki:
        grupy.setdefault(brak.klucz, []).append(brak)
    punkty = [
        f"{', '.join(f'lp={b.lp}' for b in grupa)}: {grupa[0].opis}. {grupa[0].wskazowka}"
        for grupa in grupy.values()
    ]
    return (
        "Brak danych kontrahentów w wierszach KPiR, JPK_PKPiR PRZERWANE: program nie wstawia w pola deklaracji "
        "żadnej treści zastępczej. " + " ".join(punkty)
    )


def _ustal_adres(
    conn: sqlite3.Connection,
    cfg: Konfiguracja,
    *,
    lp: int,
    rok: int,
    kol5_id_podatkowy_kraj: str | None,
) -> str:
    """Ustala K_5B dla jednego wiersza — patrz p.2 ROZBIEŻNOŚCI SCHEMY w
    docstringu modułu:

    - kol.5 ma NIP (wiersz Z kontrahentem) -> adres z
      `kontrahenci.cache` (odczyt, krawędź `jpk -> kontrahenci`). Brak
      wpisu w cache -> `jpk.brak_adresu_kontrahenta` wskazujący NIP i
      polecenie `kontrahenci sprawdz {nip}`, które go uzupełni.
    - kol.5 puste (wiersz BEZ kontrahenta: remanent, odpis
      amortyzacyjny, koszty B+R) -> adres własnej firmy z config.toml
      [firma] adres (`Konfiguracja.firma_adres`); puste pole podnosi
      `KonfiguracjaError` (program nie zgaduje adresu siedziby)."""
    if not kol5_id_podatkowy_kraj:
        return cfg.firma_adres

    _, nip = _rozbij_identyfikator(kol5_id_podatkowy_kraj)
    # `_rozbij_identyfikator` zwraca (None, None) TYLKO gdy `kol5` jest
    # puste/None — a to już wykluczone przez `if not
    # kol5_id_podatkowy_kraj: return ...` wyżej, więc `nip` jest tu
    # zawsze `str`. Typ zwracany zostaje `str | None`, bo dla INNEGO
    # wywołania (`_wiersz`, bez tej wcześniejszej straży) oba `None`
    # są realną możliwością.
    assert nip is not None
    rekord = kontrahenci_cache.pobierz(conn, nip)
    if rekord is None:
        raise BrakDanychKontrahenta(
            lp=lp,
            rok=rok,
            opis=f"NIP {nip} nie ma adresu w cache kontrahentów (K_5B, schema wymaga tego pola dla każdego wiersza)",
            wskazowka=_wskazowka_nip(nip),
            klucz=nip,
            kod="jpk.brak_adresu_kontrahenta",
        )
    return rekord.adres


def _ustal_nazwe_kontrahenta(
    conn: sqlite3.Connection,
    cfg: Konfiguracja,
    *,
    lp: int,
    rok: int,
    kol5_id_podatkowy_kraj: str | None,
) -> str:
    """K_5A (nazwa kontrahenta) dla wiersza krajowego. Wiersz bez kontrahenta (remanent,
    odpis, koszty B+R) opisuje sam podatnik, więc bierze nazwę firmy z config.toml. Wiersz
    z NIP-em bierze nazwę z `kontrahenci.cache`: w kolumnie 8 jest opis zdarzenia, a nie nazwa."""
    if not kol5_id_podatkowy_kraj:
        return cfg.firma_nazwa
    _, nip = _rozbij_identyfikator(kol5_id_podatkowy_kraj)
    assert nip is not None
    rekord = kontrahenci_cache.pobierz(conn, nip)
    if rekord is None or not rekord.nazwa:
        raise BrakDanychKontrahenta(
            lp=lp,
            rok=rok,
            opis=f"NIP {nip} nie ma nazwy w cache kontrahentów (K_5A)",
            wskazowka=_wskazowka_nip(nip),
            klucz=nip,
            kod="jpk.brak_nazwy_kontrahenta",
        )
    return rekord.nazwa


def _kontrahent_z_faktury(
    conn: sqlite3.Connection,
    *,
    lp: int,
    rok: int,
    zrodlo_typ: str | None,
    zrodlo_id: int | None,
) -> tuple[str, str]:
    """K_5A (nazwa) i K_5B (adres) kontrahenta, którego kol.5 niesie kod kraju bez numeru
    (nabywca BrakID, także krajowy) albo numer spoza Polski.

    Cache `kontrahenci` zna wyłącznie NIP, więc dla numeru zagranicznego nie ma w nim
    adresu. Adres i nazwę bierze się z faktury, z której wiersz powstał
    (`faktura_sprzedazy.nabywca_nazwa` i `nabywca_adres`, ten sam zapis co na PDF).
    Wiersz bez faktury źródłowej nie ma skąd wziąć adresu: program odmawia,
    zamiast wstawić cokolwiek zastępczego."""
    if zrodlo_typ != "faktura_sprzedazy" or zrodlo_id is None:
        raise BrakDanychKontrahenta(
            lp=lp,
            rok=rok,
            opis="kontrahent bez numeru identyfikacyjnego albo zagraniczny, a wiersz nie ma faktury sprzedaży jako źródła",
            wskazowka="adres (K_5B) bierze się tylko z faktury sprzedaży, a program nie zgaduje adresu nabywcy",
            klucz=f"wiersz:{lp}",
            kod="jpk.brak_adresu_kontrahenta",
        )
    rekord = conn.execute(
        "SELECT nabywca_nazwa, nabywca_adres FROM faktura_sprzedazy WHERE id = ?",
        (zrodlo_id,),
    ).fetchone()
    if rekord is None:
        raise BrakDanychKontrahenta(
            lp=lp,
            rok=rok,
            opis=f"faktura źródłowa id={zrodlo_id} nie istnieje w bazie",
            wskazowka="wiersz trzeba powiązać z istniejącą fakturą sprzedaży",
            klucz=f"wiersz:{lp}",
            kod="jpk.brak_adresu_kontrahenta",
        )
    return rekord[0] or "", rekord[1] or ""


def _rolnik_rr(
    conn: sqlite3.Connection,
    *,
    zrodlo_typ: str | None,
    zrodlo_id: int | None,
) -> tuple[str, str] | None:
    """K_5A i K_5B wiersza z faktury VAT RR: nazwa i adres rolnika z `rolnik_ryczaltowy`. Dotyczy
    rolnika z NIP-em i bez (wtedy K_4 jest pusty), bo rolnik zwykle nie jest w cache kontrahentów,
    a jego dane zapisane na fakturze RR są jedynym źródłem. Zwraca `None` dla każdego innego wiersza."""
    if zrodlo_typ != "faktura_zakupu" or zrodlo_id is None:
        return None
    # Faktury zapłacone przed migracją 0244 nie mają `faktura_zakupu_wystawienia_id`, a ich wpis KPiR
    # wisi na `faktura_zakupu_id`, więc tę kolumnę trzeba sprawdzić jako drugą.
    rekord = conn.execute(
        "SELECT r.nazwa, r.adres FROM faktura_rr f JOIN rolnik_ryczaltowy r ON r.id = f.rolnik_id "
        "WHERE COALESCE(f.faktura_zakupu_wystawienia_id, f.faktura_zakupu_id) = ?",
        (zrodlo_id,),
    ).fetchone()
    if rekord is None:
        return None
    return rekord[0], rekord[1]


def _zakup_poza_ksef(
    conn: sqlite3.Connection,
    *,
    lp: int,
    rok: int,
    zrodlo_typ: str | None,
    zrodlo_id: int | None,
) -> tuple[str, str, str] | None:
    """Kol. 5, nazwa i adres zagranicznego dostawcy z faktury spoza KSeF (import usług, zakup
    zagraniczny). Kol. 5 to kod kraju i numer bez prefiksu UE, jak w K_4A/K_4B, a wyprowadza się ją
    z `faktura_zakupu.kraj_dostawcy` i `dostawca_nr_vat`, nie z tego, co kiedyś zapisano w kol. 5:
    numer spoza UE bez przedrostka (same cyfry) inaczej dzieliłby się na kod kraju z pierwszych dwóch cyfr.
    Nazwa i adres idą z faktury, bo cache kontrahentów zna wyłącznie NIP. Brak adresu to odmowa,
    nie pusty K_5B. Zwraca `None` dla wierszy spoza takiej faktury (KSeF, polski dostawca, RR)."""
    if zrodlo_typ != "faktura_zakupu" or zrodlo_id is None:
        return None
    rekord = conn.execute(
        "SELECT zrodlo, kraj_dostawcy, dostawca_nr_vat, sprzedawca_nazwa, sprzedawca_adres "
        "FROM faktura_zakupu WHERE id = ?",
        (zrodlo_id,),
    ).fetchone()
    if rekord is None or rekord[0] != "poza_ksef" or rekord[1] == "PL":
        return None
    # Usługodawca zapisany z wpisem BRAK nie ma numeru: kol. 5 to sam kod kraju, więc K_4A/K_4B się nie wypisują.
    if rekord[2] == BEZ_NUMERU:
        kol5 = kol5_bez_numeru(rekord[1])
    else:
        # Kod kraju ISO (GR dla Grecji), a nie prefiks VAT UE (EL): K_4A przyjmuje tylko słownik kodów kraju.
        dostawca = klasyfikuj_dostawce(rekord[1], rekord[2])
        kol5 = dostawca.kraj + dostawca.nr_bez_kodu
    if not rekord[4]:
        raise BrakDanychKontrahenta(
            lp=lp,
            rok=rok,
            opis=f"faktura spoza KSeF id={zrodlo_id} nie ma adresu dostawcy (K_5B)",
            wskazowka=(
                f"uzupełnij go poleceniem `kpir zaksieguj adres-dostawcy --faktura {zrodlo_id} --adres ADRES`; "
                "program nie zgaduje adresu"
            ),
            klucz=f"faktura_zakupu:{zrodlo_id}",
            kod="jpk.brak_adresu_kontrahenta",
        )
    return kol5, rekord[3] or "", rekord[4]


def _wiersz_pkpir(conn: sqlite3.Connection, cfg: Konfiguracja, w: sqlite3.Row) -> WierszPKPIR:
    """Jeden wiersz KPiR z bazy do obiektu w pamięci (K_5A/K_5B ustalane tu, nie w bazie).

    Storno wycofanego zakupu nie ma źródła w `zrodlo_typ`, więc kontrahenta (K_5A/K_5B) bierze z faktury zakupu,
    której storno dotyczy, tak samo jak wpis zakupu. Kol. 5 storna jest kopią z pierwotnego wpisu."""
    kol5 = w["kol5_id_podatkowy_kraj"]
    zrodlo_typ, zrodlo_id = w["zrodlo_typ"], w["zrodlo_id"]
    if w["storno_faktury_zakupu_id"] is not None:
        zrodlo_typ, zrodlo_id = "faktura_zakupu", w["storno_faktury_zakupu_id"]
    rolnik = _rolnik_rr(conn, zrodlo_typ=zrodlo_typ, zrodlo_id=zrodlo_id)
    zakup = None
    if rolnik is None:
        zakup = _zakup_poza_ksef(conn, lp=w["lp"], rok=w["rok"], zrodlo_typ=zrodlo_typ, zrodlo_id=zrodlo_id)
    if zakup is not None:
        kol5 = zakup[0]
    kraj, nr = _rozbij_identyfikator(kol5)
    if rolnik is not None:
        kol6_nazwa, kol7_adres = rolnik
    elif zakup is not None:
        _, kol6_nazwa, kol7_adres = zakup
    elif (
        (kraj is not None and (kraj != "PL" or not nr))
        or (not kol5 and zrodlo_typ == "faktura_sprzedazy" and zrodlo_id is not None)
        or (
            kraj == "PL"
            and nr
            and zrodlo_typ == "faktura_sprzedazy"
            and zrodlo_id is not None
            and kontrahenci_cache.pobierz(conn, nr) is None
        )
    ):
        # Nabywca bez identyfikatora (BrakID), także krajowy, ma pustą kol. 5 (starsze wpisy: sam kod kraju):
        # nazwę i adres bierze się z faktury, a nie z danych firmy. Sprzedaż krajowa, której NIP-u nie ma
        # w cache, idzie tą samą drogą: program nie zgaduje nazwy, a faktura sprzedaży ją niesie.
        kol6_nazwa, kol7_adres = _kontrahent_z_faktury(
            conn,
            lp=w["lp"],
            rok=w["rok"],
            zrodlo_typ=zrodlo_typ,
            zrodlo_id=zrodlo_id,
        )
    else:
        kol6_nazwa = _ustal_nazwe_kontrahenta(
            conn,
            cfg,
            lp=w["lp"],
            rok=w["rok"],
            kol5_id_podatkowy_kraj=w["kol5_id_podatkowy_kraj"],
        )
        kol7_adres = _ustal_adres(
            conn,
            cfg,
            lp=w["lp"],
            rok=w["rok"],
            kol5_id_podatkowy_kraj=w["kol5_id_podatkowy_kraj"],
        )
    return WierszPKPIR(
        lp=w["lp"],
        rok=w["rok"],
        data_zdarzenia=w["data_zdarzenia"],
        kol3_nr_ksef=w["kol3_nr_ksef"],
        kol4_nr_dowodu=_nr_dowodu_przychodu(conn, w),
        kol5_id_podatkowy_kraj=kol5,
        kol6_nazwa=kol6_nazwa,
        kol7_adres=kol7_adres,
        kol8_opis=w["kol8_opis"],
        kol9=_dec(w["kol9_wartosc_sprzedanych_towarow"]),
        kol10=_dec(w["kol10_pozostale_przychody"]),
        kol11=_dec(w["kol11_razem_przychod"]),
        kol12=_dec(w["kol12_zakup_towarow"]),
        kol13=_dec(w["kol13_koszty_uboczne_zakupu"]),
        kol14=_dec(w["kol14_wynagrodzenia"]),
        kol15=_dec(w["kol15_pozostale_wydatki"]),
        kol16=_dec(w["kol16_razem_wydatki"]),
        kol17_wolna=_dec(w["kol17_wolna"]) if w["kol17_wolna"] is not None else None,
        kol18_koszty_br=_dec(w["kol18_koszty_br"]),
        kol19_uwagi=w["kol19_uwagi"],
    )


def zbierz(conn: sqlite3.Connection, cfg: Konfiguracja, rok: int) -> DaneRokuPKPIR:
    """Zbiera wiersze `kpir_wpis` danego roku (`ORDER BY lp` —
    deterministyczne, tożsame z kolejnością zapisu do księgi) i dane
    roczne (P_1-P_4) z `kpir.zamkniecie_roku`. Wymaga zapisanych obu
    remanentów (poczatkowy, koncowy) dla `rok` — bez nich `dochod_roczny`
    (i P_4) nie da się policzyć.

    `cfg` jest potrzebna dopiero tutaj (nie w `buduj_xml`) — ustalenie
    K_5B (`_ustal_adres`) czyta `kontrahenci.cache` (wymaga `conn`) i
    `cfg.firma_adres`, więc dzieje się przy zbieraniu danych, zanim
    powstanie `WierszPKPIR` — `kpir_wpis.kol7_adres` w bazie pozostaje
    NIETKNIĘTE (reguła 5-7), wynik trafia tylko do obiektu w pamięci."""
    conn.row_factory = sqlite3.Row

    # Plik idzie do urzędu, więc dopiero rok z zamkniętymi miesiącami i obydwoma spisami daje
    # komplet kosztów (odmowa zamiast pliku z otwartym grudniem).
    kpir_zamkniecie_roku.waliduj_kompletnosc_roku(conn, rok)
    remanent_poczatkowy = kpir_zamkniecie_roku.wartosc_remanentu(conn, rok, "poczatkowy")
    remanent_koncowy = kpir_zamkniecie_roku.wartosc_remanentu(conn, rok, "koncowy")
    if remanent_poczatkowy is None or remanent_koncowy is None:
        raise KpirError(
            f"Brak remanentu początkowego i/lub końcowego dla roku {rok} — "
            "JPK_PKPiR wymaga obu (P_1/P_2).", kod="kpir.rok_niekompletny"
        )
    # Objaśnienie 22 pkt 2 lit. a i b: spis początkowy i zakupy z kolumn 12 i 13 minus spis końcowy
    # plus wydatki z kolumny 16, pomniejszone o wynagrodzenia w naturze. `suma_kosztow_rok` już ma
    # wydatki bez spisów i natury, więc spisy dokładamy tu: początkowy plus, końcowy minus, czyli
    # minus różnica remanentów.
    # JPK_PKPiR opisuje księgę, więc sumy P_3 i P_4 idą z wpisów. Zmiany kosztu z korekt błędu rachunkowego
    # (migracja 0473) są w kosztach roku podatkowego, a nie w tej księdze, więc zdejmuje się je stąd.
    poprawa = kpir_model.suma_poprawy_kosztu(conn, f"{rok:04d}-01", f"{rok:04d}-12")
    koszty_razem = kpir_zamkniecie_roku.suma_kosztow_rok(conn, rok) - poprawa - (
        remanent_koncowy - remanent_poczatkowy
    )
    dochod = kpir_zamkniecie_roku.dochod_roczny(conn, rok) + poprawa

    rows = conn.execute(
        "SELECT * FROM kpir_wpis WHERE rok = ? ORDER BY lp", (rok,)
    ).fetchall()
    wiersze_lista: list[WierszPKPIR] = []
    braki: list[BrakDanychKontrahenta] = []
    for w in rows:
        try:
            wiersze_lista.append(_wiersz_pkpir(conn, cfg, w))
        except BrakDanychKontrahenta as blad:
            braki.append(blad)
    if braki:
        raise VatJpkError(_komunikat_brakow_kontrahentow(braki), kod=braki[0].kod)
    wiersze = tuple(wiersze_lista)

    return DaneRokuPKPIR(
        rok=rok,
        wiersze=wiersze,
        remanent_poczatkowy=remanent_poczatkowy,
        remanent_koncowy=remanent_koncowy,
        koszty_razem=koszty_razem,
        dochod=dochod,
        spisy_miesieczne=kpir_remanent_miesieczny.spisy_roku(conn, rok),
    )


def _el(parent: etree._Element, tag: str, text: object = None, **attrib: str) -> etree._Element:
    e = etree.SubElement(parent, tag, **attrib)
    if text is not None:
        e.text = str(text)
    return e


def _naglowek(root: etree._Element, rok: int, kod_urzedu: str, wytworzenie: datetime) -> None:
    naglowek = etree.SubElement(root, "Naglowek")
    _el(
        naglowek,
        "KodFormularza",
        "JPK_PKPIR",
        kodSystemowy="JPK_PKPIR (3)",
        wersjaSchemy="1-0",
    )
    _el(naglowek, "WariantFormularza", "3")
    _el(naglowek, "CelZlozenia", "1")  # 1 = złożenie po raz pierwszy (korekty poza zakresem)
    _el(naglowek, "DataWytworzeniaJPK", zegar.czas_xsd_utc(wytworzenie))
    _el(naglowek, "DataOd", f"{rok}-01-01")
    _el(naglowek, "DataDo", f"{rok}-12-31")
    _el(naglowek, "KodUrzedu", kod_urzedu)


def _podmiot1(
    root: etree._Element,
    nip: str,
    imie: str | None,
    nazwisko: str | None,
    data_urodzenia,
    email: str | None,
    nazwa_spolki: str | None,
) -> None:
    """Podatnik (`Podmiot1`). JDG to osoba fizyczna z imieniem, nazwiskiem i datą
    urodzenia. Spółka cywilna prowadzi KPiR pod własnym NIP-em, więc jej podatnikiem
    jest osoba niefizyczna z pełną nazwą (`TIdentyfikatorOsobyNiefizycznej`)."""
    podmiot1 = etree.SubElement(root, "Podmiot1", rola="Podatnik")
    if nazwa_spolki is not None:
        osoba = etree.SubElement(podmiot1, "OsobaNiefizyczna")
        _el(osoba, "NIP", nip)
        _el(osoba, "PelnaNazwa", nazwa_spolki)
        return
    osoba = etree.SubElement(podmiot1, "OsobaFizyczna")
    _el(osoba, f"{{{_NS_ETD}}}NIP", nip)
    _el(osoba, f"{{{_NS_ETD}}}ImiePierwsze", imie)
    _el(osoba, f"{{{_NS_ETD}}}Nazwisko", nazwisko)
    _el(
        osoba,
        f"{{{_NS_ETD}}}DataUrodzenia",
        data_urodzenia.isoformat() if hasattr(data_urodzenia, "isoformat") else str(data_urodzenia),
    )
    _el(osoba, "Email", email)


def _pkpir_info(root: etree._Element, dane: DaneRokuPKPIR) -> None:
    info = etree.SubElement(root, "PKPIRInfo")
    _el(info, "P_1", str(dane.remanent_poczatkowy))
    _el(info, "P_2", str(dane.remanent_koncowy))
    _el(info, "P_3", str(dane.koszty_razem))
    _el(info, "P_4", str(dane.dochod))


def _nr_dowodu_przychodu(conn: sqlite3.Connection, w: sqlite3.Row) -> str | None:
    """Kol. 4 wpisu przychodu. Wpis z faktury sprzedaży, któremu zapisano pusty numer (sprzed poprawki
    zapisu), dostaje numer tej faktury, a nie numer KPiR; wpis bez dokumentu zostaje bez zmian."""
    if w["kol4_nr_dowodu"] or w["zrodlo_typ"] != "faktura_sprzedazy" or w["zrodlo_id"] is None:
        return w["kol4_nr_dowodu"]
    rekord = conn.execute("SELECT numer FROM faktura_sprzedazy WHERE id = ?", (w["zrodlo_id"],)).fetchone()
    if rekord is None:
        raise VatJpkError(
            f"Wiersz lp={w['lp']} (rok {w['rok']}): faktura sprzedaży id={w['zrodlo_id']} nie istnieje, "
            "więc nie ma numeru dowodu do K_3A. Generowanie JPK_PKPiR PRZERWANE.",
            kod="jpk.brak_numeru_dowodu",
        )
    return str(rekord[0])


def _nr_dowodu(w: WierszPKPIR) -> str:
    """K_3A (Nr dowodu księgowego) — WYMAGANY przez schemę. USTALENIE:
    gdy kol.4 puste, używamy numeru KSeF (kol.3), a gdy i tego brak,
    numeru wewnętrznego 'KPIR/{rok}/{lp}' (ten sam wzorzec co numeracja
    pozycji księgi — jednoznaczny i deterministyczny). Patrz ROZBIEŻNOŚCI
    SCHEMY p.2 w docstringu modułu."""
    if w.kol4_nr_dowodu:
        return w.kol4_nr_dowodu
    if w.kol3_nr_ksef:
        return w.kol3_nr_ksef
    return f"KPIR/{w.rok}/{w.lp}"


def _kontrahent_nazwa(w: WierszPKPIR) -> str:
    """K_5A (Kontrahent - imię i nazwisko/firma) — WYMAGANY przez schemę.
    `kol6_nazwa` jest celowo puste przy identyfikacji po NIP (reguła 5-7), więc nazwę
    dostarcza `_ustal_nazwe_kontrahenta`. Opis zdarzenia (kol.8) nie jest nazwą
    kontrahenta i nigdy nie trafia do K_5A."""
    if not w.kol6_nazwa:
        raise VatJpkError(
            f"Wiersz lp={w.lp} (rok {w.rok}): brak nazwy kontrahenta (K_5A). Generowanie "
            "JPK_PKPiR PRZERWANE.",
            kod="jpk.brak_nazwy_kontrahenta",
        )
    return w.kol6_nazwa


def _kontrahent_adres(w: WierszPKPIR) -> str:
    """K_5B (Kontrahent - adres) — WYMAGANY przez schemę; `kol7_adres`
    nie jest dziś nigdzie zbierany przez `kpir.model`. USTALENIE: program NIE zgaduje i NIE wstawia żadnej treści
    zastępczej w pole deklaracji — brak danych podnosi
    `jpk.brak_adresu_kontrahenta` i przerywa generowanie pliku. Patrz
    ROZBIEŻNOŚCI SCHEMY p.2 w docstringu modułu."""
    if not w.kol7_adres:
        raise VatJpkError(
            f"Wiersz lp={w.lp} (rok {w.rok}): brak adresu kontrahenta "
            "(K_5B) w kpir_wpis.kol7_adres. Schema JPK_PKPiR(3) wymaga "
            "tego pola dla KAŻDEGO wiersza (brak minOccurs=\"0\", typ "
            "TZnakowyJPK ma minLength=1) i nie przewiduje żadnego "
            "wyjątku dla kontrahenta identyfikowanego przez NIP. "
            "Generowanie JPK_PKPiR PRZERWANE: program nie wstawia w "
            "pole deklaracji żadnej treści zastępczej. Uzupełnij adres "
            "kontrahenta (patrz p.2 ROZBIEŻNOŚCI SCHEMY w docstringu "
            "jpk/pkpir.py), zanim ten wiersz da się wysłać do urzędu.", kod="jpk.brak_adresu_kontrahenta"
        )
    return w.kol7_adres


def _rozbij_identyfikator(kol5: str | None) -> tuple[str | None, str | None]:
    """K_4A (kod kraju) / K_4B (nr identyfikacji podatkowej) — schema
    dzieli na dwa pola to, co `kpir.model` zapisuje razem w kol.5 jako
    jeden ciąg: kod kraju ISO (dwa znaki) i numer bez prefiksu. Dla
    kontrahenta krajowego to 'PL{nip}', dla zagranicznego np. 'DE{numer VAT UE}'."""
    if not kol5:
        return None, None
    return kol5[:2], kol5[2:]


def _wiersz(parent: etree._Element, w: WierszPKPIR) -> None:
    el = etree.SubElement(parent, "PKPIRWiersz")
    _el(el, "K_1", str(w.lp))
    _el(el, "K_2", w.data_zdarzenia)
    _el(el, "K_3A", _nr_dowodu(w))
    if w.kol3_nr_ksef:
        _el(el, "K_3B", w.kol3_nr_ksef)
    kod_kraju, nr_id = _rozbij_identyfikator(w.kol5_id_podatkowy_kraj)
    # Kol. 5 z samym kodem kraju nie ma numeru identyfikacyjnego: K_4A i K_4B wtedy się nie wypisują, bo pusty element K_4B nie jest wartością tego pola.
    if kod_kraju and nr_id:
        _el(el, "K_4A", kod_kraju)
        _el(el, "K_4B", nr_id)
    _el(el, "K_5A", _kontrahent_nazwa(w))
    _el(el, "K_5B", _kontrahent_adres(w))
    _el(el, "K_6", w.kol8_opis)
    if w.kol9:
        _el(el, "K_7", str(w.kol9))
    if w.kol10:
        _el(el, "K_8", str(w.kol10))
    if w.kol11:
        _el(el, "K_9", str(w.kol11))
    if w.kol12:
        _el(el, "K_10", str(w.kol12))
    if w.kol13:
        _el(el, "K_11", str(w.kol13))
    if w.kol14:
        _el(el, "K_12", str(w.kol14))
    if w.kol15:
        _el(el, "K_13", str(w.kol15))
    if w.kol16:
        _el(el, "K_14", str(w.kol16))
    if w.kol17_wolna:
        _el(el, "K_15", str(w.kol17_wolna))
    if w.kol18_koszty_br:
        # K_16A (opis) + K_16B (kwota) — para wymagana razem przez schemę.
        # `kol18_koszty_br` w `kpir_wpis` nie ma osobnego pola na opis —
        # patrz ROZBIEŻNOŚCI SCHEMY p.2 w docstringu modułu.
        _el(el, "K_16A", "Koszty działalności badawczo-rozwojowej (art. 26e ustawy o PIT)")
        _el(el, "K_16B", str(w.kol18_koszty_br))
    if w.kol19_uwagi:
        _el(el, "K_17", w.kol19_uwagi)


def _pkpir_ctrl(root: etree._Element, dane: DaneRokuPKPIR) -> None:
    ctrl = etree.SubElement(root, "PKPIRCtrl")
    _el(ctrl, "LiczbaWierszy", str(len(dane.wiersze)))
    suma_przychodow = sum((w.kol11 for w in dane.wiersze), _ZERO)
    _el(ctrl, "SumaPrzychodow", str(suma_przychodow))


def buduj_xml(
    dane: DaneRokuPKPIR,
    *,
    nip: str,
    imie: str | None = None,
    nazwisko: str | None = None,
    data_urodzenia=None,
    email: str | None = None,
    kod_urzedu: str,
    data_wytworzenia: datetime | None = None,
    nazwa_spolki: str | None = None,
) -> bytes:
    """Zwraca gotowe do walidacji/wysyłki bajty XML (UTF-8, z deklaracją).

    `data_wytworzenia`: WSTRZYKIWANA — do testów determinizmu wołający
    MUSI podać wartość jawnie (domyślnie `zegar.teraz()` tylko gdy
    `None`, tak jak w `jpk.v7m.buduj_xml`)."""
    wytworzenie = data_wytworzenia or zegar.teraz()

    nsmap = {None: _NS_MAIN, "etd": _NS_ETD}
    root = etree.Element("JPK", nsmap=nsmap)

    _naglowek(root, dane.rok, kod_urzedu, wytworzenie)
    _podmiot1(root, nip, imie, nazwisko, data_urodzenia, email, nazwa_spolki)
    _pkpir_info(root, dane)
    # Spisy z natury w ciągu roku idą osobnymi elementami PKPIRSpis przed wierszami (schemat dopuszcza ich wiele).
    for data_spisu, wartosc in dane.spisy_miesieczne:
        spis = etree.SubElement(root, "PKPIRSpis")
        _el(spis, "P_5A", data_spisu.isoformat())
        _el(spis, "P_5B", str(wartosc))
    for w in dane.wiersze:
        _wiersz(root, w)
    _pkpir_ctrl(root, dane)

    return do_bajtow(root)


@dataclass(frozen=True)
class WynikGeneracjiPKPIR:
    rok: int
    sciezka_xml: Path
    dane: DaneRokuPKPIR
    xml_bytes: bytes


def generuj(
    conn: sqlite3.Connection,
    cfg: Konfiguracja,
    rok: int,
    *,
    data_wytworzenia: datetime | None = None,
    nazwa_spolki: str | None = None,
) -> WynikGeneracjiPKPIR:
    """Orkiestracja pełnego łańcucha `jpk pkpir --rok`:
    zbiera dane z KPIR (`zbierz`, czysty konsument), buduje XML, waliduje
    wobec XSD (`JPK_PKPiR(3).xsd`; podschematy rozwiązywane lokalnie,
    bez sieci — patrz `src/eliczydlo/jpk/README.md`) i zwraca bajty wraz z
    ścieżką `20_BIEZACE/{rok}/jpk/`. Niczego nie zapisuje na dysk: zapis
    robi `uslugi.jpk.generuj_pkpir` przez `core.plik_wyniku`, z wpisem w
    dzienniku."""
    dane = zbierz(conn, cfg, rok)
    wytworzenie = data_wytworzenia or zegar.teraz()

    # Kolejność walidacji configu jest umowna, ale ŚWIADOMA — patrz
    # `jpk.v7m.generuj` (ten sam wzorzec, tam z komentarzem odsyłającym
    # do `test_gui_vat_jpk.py`): najpierw tanie odczyty właściwości `cfg`
    # (bez I/O), dopiero potem `kod_urzedu_dla_okresu`, które odpytuje
    # `profil_podatkowy` w bazie.
    nip = cfg.firma_nip
    imie: str | None
    nazwisko: str | None
    data_urodzenia: date | None
    email: str | None
    # Spółka nie ma `[podatnik]`, więc jej dane osoby fizycznej nie istnieją i nie
    # wolno ich czytać (odczyt rzuciłby odmową konfiguracji).
    if nazwa_spolki is None:
        imie = cfg.podatnik_imie
        nazwisko = cfg.podatnik_nazwisko
        data_urodzenia = cfg.podatnik_data_urodzenia
        email = cfg.podatnik_email
    else:
        imie = nazwisko = email = None
        data_urodzenia = None

    kod_urzedu = podatki_profil.kod_urzedu_dla_okresu(
        cfg,
        conn,
        pierwszy_dzien_okresu=date(rok, 1, 1),
        ostatni_dzien_okresu=date(rok, 12, 31),
        data_wytworzenia=wytworzenie.date(),
    )

    xml_bytes = buduj_xml(
        dane,
        nip=nip,
        imie=imie,
        nazwisko=nazwisko,
        data_urodzenia=data_urodzenia,
        email=email,
        kod_urzedu=kod_urzedu,
        data_wytworzenia=wytworzenie,
        nazwa_spolki=nazwa_spolki,
    )

    xsd_sciezka = cfg.sciezka("xsd") / "JPK_PKPiR(3).xsd"
    WalidatorXSD(xsd_sciezka).waliduj_lub_wyjatek(xml_bytes)

    sciezka_xml = cfg.sciezka("biezace") / str(rok) / "jpk" / f"JPK_PKPiR_{rok}.xml"

    return WynikGeneracjiPKPIR(rok=rok, sciezka_xml=sciezka_xml, dane=dane, xml_bytes=xml_bytes)
