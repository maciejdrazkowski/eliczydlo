"""Usługa JPK_KR_PD: generowanie pliku, potwierdzanie zer, podgląd.

Jedyne miejsce, które zapisuje do bazy i pisze plik dla JPK_KR_PD. CLI,
okno i strona wołają funkcje stąd przez `klienci.polecenia`.

Kolejność generowania: odczyt i wszystkie odmowy (okres, dekrety, konta,
zera bez potwierdzenia, zakres spółki bez potwierdzenia) → budowa XML → walidacja XSD → zapis wpisu w
dzienniku zdarzeń razem z bajtami pliku → plik na dysku po commicie (`zapisz_wpis_z_plikiem`, jak w `jpk.v7m`).
Odmowa przed zapisem pliku oznacza, że nic nie powstaje na dysku ani w bazie.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from eliczydlo.bledy import KonfiguracjaError, KsiegiError, NieprawidloweDaneError
from eliczydlo.core import dziennik
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.core.plik_wyniku import zalegly_zapis, zapisz_wpis_z_plikiem
from eliczydlo.core.transakcja import transakcja
from eliczydlo.core.xsd import WalidatorXSD
from eliczydlo.jpk import kr_pd as jpk_kr_pd
from eliczydlo.ksiegi.model import OkresObrotowy, okres_po_id
from eliczydlo.uslugi import cit as uslugi_cit
from eliczydlo.uslugi.ksiegi_dokumenty import prowadzi_ksiegi_handlowe
from eliczydlo.uslugi.wejscie import operacja

ENCJA_PLIKU = "jpk_kr_pd"
ENCJA_ZER = "jpk_kr_pd_zera"
ENCJA_ZAKRESU = "jpk_kr_pd_zakres"
#: Zakresy, których program NIE wykrywa, a które właściciel musi potwierdzić
#: przed zapisem pliku. Jednostki z Załącznika nr 3 nie mają odpowiednika w profilu
#: podatkowym ani w planie kont. CIT estoński program wykrywa z kartoteki CIT
#: (`Znacznik_EST`), więc nie wymaga potwierdzenia.
ZAKRESY_NIEWYKRYWALNE: tuple[str, ...] = ("zalacznik_3",)
#: Operacje dziennika, które zapisały plik złożenia pierwotnego za okres.
_OPERACJE_ZLOZENIA = frozenset({"jpk.kr_pd.generuj", "jpk.kr_pd.nadpisanie"})


@dataclass(frozen=True)
class WynikGeneracjiKrPd:
    okres_id: int
    sciezka_xml: Path
    xml_bytes: bytes
    dane: jpk_kr_pd.DaneKrPd
    ostrzezenia: tuple[str, ...]
    nadpisano: bool


@dataclass(frozen=True)
class StanZer:
    """Pola RPD równe zero: które są już potwierdzone, a które czekają."""

    zera: tuple[str, ...]
    potwierdzone: tuple[str, ...]
    do_potwierdzenia: tuple[str, ...]


def podmiot_firmy(cfg: Konfiguracja) -> jpk_kr_pd.Podmiot:
    """Dane podmiotu z `config.toml [firma]` do nagłówka JPK_KR_PD i deklaracji CIT-8E."""
    siedziba = cfg.firma_siedziba
    wymagane: dict[str, str] = {}
    for klucz in ("wojewodztwo", "powiat", "gmina", "miejscowosc", "kod_pocztowy", "nr_domu"):
        wartosc = siedziba[klucz]
        if wartosc is None:
            raise KonfiguracjaError(
                f"config.toml [firma] siedziba_{klucz} nie jest ustawiony.",
                kod="konfiguracja.firma_siedziba",
            )
        wymagane[klucz] = wartosc
    return jpk_kr_pd.Podmiot(
        nip=cfg.firma_nip,
        nazwa=cfg.firma_nazwa,
        regon=cfg.firma_regon,
        siedziba=jpk_kr_pd.Siedziba(
            wojewodztwo=wymagane["wojewodztwo"],
            powiat=wymagane["powiat"],
            gmina=wymagane["gmina"],
            miejscowosc=wymagane["miejscowosc"],
            kod_pocztowy=wymagane["kod_pocztowy"],
            nr_domu=wymagane["nr_domu"],
            ulica=siedziba["ulica"],
            nr_lokalu=siedziba["nr_lokalu"],
        ),
    )


def _sciezka_pliku(cfg: Konfiguracja, okres: OkresObrotowy) -> Path:
    """Plik złożenia pierwotnego za okres w `biezace/<rok>/jpk`. Rok z końca okresu, jak w
    `uslugi.cit`. Nazwa niesie daty okresu, więc dwa okresy nie kolidują."""
    katalog = cfg.sciezka("biezace") / str(okres.data_do.year) / "jpk"
    return katalog / f"JPK_KR_PD_{okres.data_od.isoformat()}_{okres.data_do.isoformat()}.xml"


def _sciezka_korekty(zlozenie: Path, numer: int) -> Path:
    """Plik korekty obok złożenia: `..._korekta.xml`, potem `..._korekta2.xml` i tak dalej."""
    sufiks = "_korekta" if numer == 1 else f"_korekta{numer}"
    return zlozenie.with_name(f"{zlozenie.stem}{sufiks}.xml")


def _istnieje_lub_czeka(conn: sqlite3.Connection, sciezka: Path) -> bool:
    """Plik jest na dysku albo jego zapis czeka w `plik_oczekujacy`. Nazwa zajęta przez taki zapis nie może dostać
    drugiej korekty ani pozwolić na nadpisanie złożenia: po commicie plik i tak powstanie."""
    return sciezka.exists() or zalegly_zapis(conn, sciezka)


def _pierwsza_wolna_korekta(conn: sqlite3.Connection, zlozenie: Path) -> Path:
    """Pierwsza nazwa korekty, której nie ma ani na dysku, ani w `plik_oczekujacy`. Plik złożenia i wcześniejsze korekty zostają bajt w bajt,
    bo są dowodem tego, co poszło do urzędu."""
    numer = 1
    while _istnieje_lub_czeka(conn, _sciezka_korekty(zlozenie, numer)):
        numer += 1
    return _sciezka_korekty(zlozenie, numer)


def _najnowszy_plik(conn: sqlite3.Connection, zlozenie: Path) -> Path:
    """Plik, który program pobiera i pokazuje za okres: ostatnia korekta, a bez korekty złożenie pierwotne."""
    najnowszy = zlozenie
    numer = 1
    while _istnieje_lub_czeka(conn, _sciezka_korekty(zlozenie, numer)):
        najnowszy = _sciezka_korekty(zlozenie, numer)
        numer += 1
    return najnowszy


def _wymagaj_ksiag_handlowych(cfg: Konfiguracja) -> None:
    """JPK_KR_PD dotyczy wyłącznie podmiotu na księgach handlowych. KPiR ma
    własny JPK_PKPiR, więc odmowa idzie przed jakimkolwiek odczytem."""
    if not prowadzi_ksiegi_handlowe(cfg):
        raise KsiegiError(
            "JPK_KR_PD dotyczy spółki prowadzącej księgi handlowe. Ten podmiot prowadzi KPiR.",
            kod="ksiegi.jpk_kr_pd_tor_kpir",
        )


def _operacje_pliku(conn: sqlite3.Connection, okres_id: int) -> frozenset[str]:
    """Operacje dziennika za okres dotyczące pliku JPK_KR_PD: złożenie, nadpisanie i korekty."""
    wpisy = dziennik.wpisy_encji(conn, encja=ENCJA_PLIKU, encja_id=okres_id)
    return frozenset(str(wpis["operacja"]) for wpis in wpisy)


def _potwierdzone_zera(conn: sqlite3.Connection, okres_id: int) -> frozenset[str]:
    potwierdzone: set[str] = set()
    for wpis in dziennik.wpisy_encji(conn, encja=ENCJA_ZER, encja_id=okres_id):
        potwierdzone.update(json.loads(str(wpis["dane_po"]))["pola"])
    return frozenset(potwierdzone)


def _potwierdzone_zakresy(conn: sqlite3.Connection, okres_id: int) -> frozenset[str]:
    potwierdzone: set[str] = set()
    for wpis in dziennik.wpisy_encji(conn, encja=ENCJA_ZAKRESU, encja_id=okres_id):
        potwierdzone.update(json.loads(str(wpis["dane_po"]))["zakresy"])
    return frozenset(potwierdzone)


def _czy_estonski(conn: sqlite3.Connection, okres: OkresObrotowy) -> bool:
    """Spółka na ryczałcie od dochodów spółek na koniec okresu: znacznik `Znacznik_EST` w pliku."""
    profil = uslugi_cit.profil_lub_brak(conn, na_dzien=okres.data_do)
    return profil is not None and profil.status_podatnika == "ryczalt"


def _sciezka_xsd(cfg: Konfiguracja) -> Path:
    return cfg.sciezka("xsd") / jpk_kr_pd.NAZWA_SCHEMATU


def generuj(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    okres_id: int,
    *,
    kontekst: Kontekst,
    nadpisz: bool = False,
    korekta: bool = False,
    data_wytworzenia: datetime | None = None,
) -> WynikGeneracjiKrPd:
    """Generuje JPK_KR_PD za okres. Odmowa z przyczyną, gdy cokolwiek nie
    przechodzi: okres, dekrety, konta, adres, zera bez potwierdzenia, zakres
    spółki bez potwierdzenia, złożenie pierwotne istniejące bez `nadpisz`, korekta bez złożenia, błąd XSD.
    Korekta (CelZlozenia 2) nigdy nie nadpisuje pliku: zapisuje się do pierwszej wolnej nazwy `_korekta`, `_korekta2`,
    a flaga `nadpisz` jej nie dotyczy."""
    _wymagaj_ksiag_handlowych(cfg)
    with operacja(conn, kontekst), transakcja(conn):
        okres = okres_po_id(conn, okres_id)
        uslugi_cit.wymagaj_aktualnego_nkup_limitu(conn, okres_id=okres.id, do_miesiaca=None)
        dane = jpk_kr_pd.zbierz(
            conn,
            okres=okres,
            podmiot=podmiot_firmy(cfg),
            sciezka_xsd=_sciezka_xsd(cfg),
            osoba_domyslna=lambda: cfg.firma_osoba_odpowiedzialna,
            znacznik_est=_czy_estonski(conn, okres),
        )

        potwierdzone = _potwierdzone_zera(conn, okres.id)
        brak = [pole for pole in dane.zera if pole not in potwierdzone]
        if brak:
            opisy = "; ".join(f"{p} ({jpk_kr_pd.OPIS_POL_RPD[p]})" for p in brak)
            raise KsiegiError(
                f"Pola RPD równe zero bez potwierdzenia: {opisy}. Zero w RPD wymaga "
                "wpisu w dzienniku zdarzeń. Potwierdź je poleceniem `jpk kr-pd "
                f"potwierdz-zera --okres-id {okres.id} --pola {','.join(brak)}`.",
                kod="ksiegi.jpk_kr_pd_zera_bez_potwierdzenia",
            )

        brak_zakresow = [z for z in ZAKRESY_NIEWYKRYWALNE if z not in _potwierdzone_zakresy(conn, okres.id)]
        if brak_zakresow:
            raise KsiegiError(
                "Zakres spółki nie jest potwierdzony: " + ", ".join(brak_zakresow) + ". Program nie wykrywa "
                "tych przypadków, więc plik nie powstanie bez potwierdzenia. Potwierdź poleceniem `jpk kr-pd "
                f"potwierdz-zakres --okres-id {okres.id} --zakresy {','.join(brak_zakresow)}`.",
                kod="ksiegi.jpk_kr_pd_zakres_niepotwierdzony",
            )

        wytworzenie = data_wytworzenia or datetime.now(UTC)
        xml_bytes = jpk_kr_pd.buduj_xml(
            dane, kod_urzedu=_kod_urzedu(cfg), data_wytworzenia=wytworzenie, korekta=korekta
        )

        wynik_xsd = WalidatorXSD(_sciezka_xsd(cfg)).waliduj(xml_bytes)
        if not wynik_xsd.ok:
            raise NieprawidloweDaneError(
                "Plik JPK_KR_PD nie przechodzi walidacji XSD: " + wynik_xsd.bledy[0],
                kod="jpk.kr_pd_xsd",
            )

        zlozenie = _sciezka_pliku(cfg, okres)
        operacje = _operacje_pliku(conn, okres.id)
        if korekta:
            if zalegly_zapis(conn, zlozenie):
                raise KsiegiError(
                    f"Plik złożenia za okres „{okres.nazwa}” ma nowszą wersję, która nie została zapisana na dysku. "
                    "W Centrum systemu > Diagnostyka naciśnij „Zapisz zaległe pliki” (albo uruchom `eliczydlo plik ponow`), a potem zrób korektę.",
                    kod="jpk.plik_zalegly_zapis",
                )
            if not (zlozenie.exists() or operacje & _OPERACJE_ZLOZENIA):
                raise KsiegiError(
                    "Korekta wymaga pliku za ten okres, który już zapisano. Za okres nie ma pliku, więc to "
                    "złożenie pierwsze: uruchom bez korekty.",
                    kod="ksiegi.jpk_kr_pd_korekta_bez_pliku",
                )
            sciezka = _pierwsza_wolna_korekta(conn, zlozenie)
            nadpisano = False
        else:
            if _najnowszy_plik(conn, zlozenie) != zlozenie or "jpk.kr_pd.korekta" in operacje:
                raise KsiegiError(
                    f"Za okres „{okres.nazwa}” jest już korekta JPK_KR_PD. Złożenia pierwotnego po korekcie się "
                    "nie nadpisuje: urząd ma je jako dowód. Kolejną zmianę zapisuje się jako korektę.",
                    kod="ksiegi.jpk_kr_pd_jest_korekta",
                )
            sciezka = zlozenie
            nadpisano = _istnieje_lub_czeka(conn, sciezka)
            if nadpisano and not nadpisz:
                raise KsiegiError(
                    f"Plik {sciezka.name} już istnieje. Nie nadpisuję go po cichu: "
                    "podaj --nadpisz, a zostanie to zapisane w dzienniku zdarzeń.",
                    kod="ksiegi.jpk_kr_pd_plik_istnieje",
                )

        sha256 = hashlib.sha256(xml_bytes).hexdigest()
        zapisz_wpis_z_plikiem(
            conn,
            operacja="jpk.kr_pd.korekta" if korekta else ("jpk.kr_pd.nadpisanie" if nadpisano else "jpk.kr_pd.generuj"),
            encja=ENCJA_PLIKU,
            sciezka=sciezka,
            bajty=xml_bytes,
            dane_po={
                "sciezka": str(sciezka),
                "sha256": sha256,
                "dekrety": len(dane.dzienniki),
                "zapisy": sum(len(d.zapisy) for d in dane.dzienniki),
                "osoby_odpowiedzialne": sorted({d.d_9 for d in dane.dzienniki}),
                "potwierdzone_zera": sorted(potwierdzone & set(dane.zera)),
                "ostrzezenia": list(dane.ostrzezenia),
            },
            encja_id=okres.id,
        )

    return WynikGeneracjiKrPd(
        okres_id=okres.id,
        sciezka_xml=sciezka,
        xml_bytes=xml_bytes,
        dane=dane,
        ostrzezenia=dane.ostrzezenia,
        nadpisano=nadpisano,
    )


def _kod_urzedu(cfg: Konfiguracja) -> str:
    return cfg.kod_urzedu_skarbowego


def stan_zer(cfg: Konfiguracja, conn: sqlite3.Connection, okres_id: int) -> StanZer:
    _wymagaj_ksiag_handlowych(cfg)
    okres = okres_po_id(conn, okres_id)
    uslugi_cit.wymagaj_aktualnego_nkup_limitu(conn, okres_id=okres.id, do_miesiaca=None)
    rpd = jpk_kr_pd.stan_rpd(conn, okres)
    zera = tuple(pole for pole in jpk_kr_pd.POLA_RPD if rpd[pole] == 0)
    potwierdzone = _potwierdzone_zera(conn, okres.id)
    return StanZer(
        zera=zera,
        potwierdzone=tuple(p for p in zera if p in potwierdzone),
        do_potwierdzenia=tuple(p for p in zera if p not in potwierdzone),
    )


def potwierdz_zera(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    okres_id: int,
    pola: Sequence[str],
    *,
    kontekst: Kontekst,
) -> StanZer:
    """Zapisuje w dzienniku, że użytkownik potwierdza zero w podanych polach
    RPD za zamknięty okres. Niezerowe pole to odmowa: potwierdzać można
    wyłącznie zero, a nie kwotę."""
    _wymagaj_ksiag_handlowych(cfg)
    if not pola:
        raise NieprawidloweDaneError("Nie podano pól RPD do potwierdzenia.", kod="ksiegi.jpk_kr_pd_brak_pol")
    nieznane = [p for p in pola if p not in jpk_kr_pd.POLA_RPD]
    if nieznane:
        raise NieprawidloweDaneError(
            f"Nieznane pola RPD: {', '.join(nieznane)}. Dozwolone: {', '.join(jpk_kr_pd.POLA_RPD)}.",
            kod="ksiegi.jpk_kr_pd_nieznane_pole",
        )
    with operacja(conn, kontekst), transakcja(conn):
        okres = okres_po_id(conn, okres_id)
        if okres.status != "zamkniety":
            raise KsiegiError(
                f"Okres „{okres.nazwa}” nie jest zamknięty. Zera w RPD potwierdza się "
                "za zamknięty okres.",
                kod="ksiegi.jpk_kr_pd_okres_otwarty",
            )
        uslugi_cit.wymagaj_aktualnego_nkup_limitu(conn, okres_id=okres.id, do_miesiaca=None)
        rpd = jpk_kr_pd.stan_rpd(conn, okres)
        niezerowe = [p for p in pola if rpd[p] != 0]
        if niezerowe:
            raise NieprawidloweDaneError(
                "Potwierdzać można wyłącznie zero, a pola "
                + ", ".join(niezerowe)
                + " mają wartość różną od zera.",
                kod="ksiegi.jpk_kr_pd_potwierdzenie_niezerowe",
            )
        liczba_wpisow = conn.execute(
            "SELECT COUNT(*) FROM roznica_podatkowa WHERE okres_id = ?", (okres.id,)
        ).fetchone()[0]
        dziennik.zapisz(
            conn,
            "jpk.kr_pd.potwierdz_zera",
            ENCJA_ZER,
            dane_po={
                "pola": sorted(set(pola)),
                "stan": {
                    "wartosci_grosze": rpd,
                    "wpisy_ewidencji_roznic": liczba_wpisow,
                },
            },
            encja_id=okres.id,
        )
    return stan_zer(cfg, conn, okres_id)


def potwierdz_zakres(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    okres_id: int,
    zakresy: Sequence[str],
    *,
    kontekst: Kontekst,
) -> None:
    """Zapisuje w dzienniku, że właściciel potwierdza zakres spółki, którego program
    nie wykrywa (Załącznik nr 3). Potwierdzenie jest jawne: bez niego
    `generuj` odmawia. Nieznana nazwa to odmowa, nie cicha akceptacja."""
    _wymagaj_ksiag_handlowych(cfg)
    if not zakresy:
        raise NieprawidloweDaneError("Nie podano zakresu do potwierdzenia.", kod="ksiegi.jpk_kr_pd_brak_zakresu")
    nieznane = [z for z in zakresy if z not in ZAKRESY_NIEWYKRYWALNE]
    if nieznane:
        raise NieprawidloweDaneError(
            f"Nieznany zakres: {', '.join(nieznane)}. Dozwolone: {', '.join(ZAKRESY_NIEWYKRYWALNE)}.",
            kod="ksiegi.jpk_kr_pd_nieznany_zakres",
        )
    with operacja(conn, kontekst), transakcja(conn):
        okres = okres_po_id(conn, okres_id)
        if okres.status != "zamkniety":
            raise KsiegiError(
                f"Okres „{okres.nazwa}” nie jest zamknięty. Zakres potwierdza się za zamknięty okres.",
                kod="ksiegi.jpk_kr_pd_okres_otwarty",
            )
        dziennik.zapisz(
            conn,
            "jpk.kr_pd.potwierdz_zakres",
            ENCJA_ZAKRESU,
            dane_po={"zakresy": sorted(set(zakresy))},
            encja_id=okres.id,
        )


def sciezka_zapisanego(cfg: Konfiguracja, conn: sqlite3.Connection, okres_id: int) -> Path:
    """Plik wygenerowany za okres, gotowy do pobrania: ostatnia korekta, a bez korekty złożenie. Odmawia, gdy go nie ma."""
    _wymagaj_ksiag_handlowych(cfg)
    okres = okres_po_id(conn, okres_id)
    sciezka = _najnowszy_plik(conn, _sciezka_pliku(cfg, okres))
    if zalegly_zapis(conn, sciezka):
        raise KsiegiError(
            f"Plik JPK_KR_PD za okres „{okres.nazwa}” ma nowszą wersję, która nie została zapisana na dysku. "
            "W Centrum systemu > Diagnostyka naciśnij „Zapisz zaległe pliki” (albo uruchom `eliczydlo plik ponow`), a potem pobierz plik ponownie.",
            kod="jpk.plik_zalegly_zapis",
        )
    if not sciezka.exists():
        raise KsiegiError(
            f"Nie ma pliku JPK_KR_PD za okres „{okres.nazwa}”. Najpierw wygeneruj go.",
            kod="ksiegi.jpk_kr_pd_brak_pliku",
        )
    return sciezka


def podglad_zapisanego(cfg: Konfiguracja, conn: sqlite3.Connection, okres_id: int) -> jpk_kr_pd.PodgladKrPd:
    """Podgląd pliku wygenerowanego za okres: sumy liczone z samego pliku."""
    return jpk_kr_pd.podglad(sciezka_zapisanego(cfg, conn, okres_id).read_bytes())


def podglad_z_bajtow(bajty: bytes) -> jpk_kr_pd.PodgladKrPd:
    """Podgląd pliku wskazanego przez użytkownika (bajty z dysku)."""
    return jpk_kr_pd.podglad(bajty)
