"""Kompozycja "wyślij JPK_V7M albo JPK_V7K już wygenerowany + zapisz wynik/UPO".
Wysyłka JPK jest nieodwracalna i idzie do urzędu; sieć tylko w workera
albo na polecenie. Transport biegnie na prawdziwym kontrakcie usługi
e-Dokumenty MF (``jpk.bramka``), testy na atrapie transportu.

Przed tą orkiestracja (odczyt `sciezka_xml` z `jpk_v7m_deklaracja`,
wywołanie `jpk.bramka.wyslij`, zapisanie UPO na dysk, zapis wiersza
`jpk_v7m_wysylka` — także przy odrzuceniu) mieszkała WYŁĄCZNIE w
`eliczydlo.__main__._polecenie_jpk_wyslij` — dokładnie ten sam rodzaj
luki, jaką zamykało dla siedmiu miejsc `_eksportuj_po_zmianie` (sekcja
0: "GUI powtarzające te kompozycje byłoby drugą implementacją
tej samej logiki"). Ten moduł jest teraz JEDYNYM miejscem tej
kompozycji — CLI jest w tym samym kroku przepięte na wołanie tej funkcji.
"""

from __future__ import annotations

import hashlib
import re
import sqlite3
from decimal import Decimal
from dataclasses import dataclass, replace
from collections.abc import Sequence
from typing import Literal
from datetime import datetime
from pathlib import Path

import httpx

from eliczydlo.bledy import NieprawidloweDaneError, PodatkiError, VatJpkError, nazwa_bledu
from eliczydlo.core import dziennik, zegar
from eliczydlo.core.kwoty import formatuj_kwote, parsuj_kwote
from eliczydlo.core.db import wymagany_lastrowid
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.core.plik_wyniku import zalegly_zapis, zapisz_wpis_z_plikiem
from eliczydlo.core.pliki import zapisz_atomowo
from eliczydlo.core.transakcja import transakcja
from eliczydlo.core.xsd import WalidatorXSD
from eliczydlo.jpk import bramka as jpk_bramka
from eliczydlo.jpk import dane as jpk_dane
from eliczydlo.jpk import podglad as jpk_podglad
from eliczydlo.jpk import pkpir as jpk_pkpir
from eliczydlo.jpk import v7k as jpk_v7k
from eliczydlo.jpk import st as jpk_st
from eliczydlo.jpk import szyfrowanie as jpk_szyfrowanie
from eliczydlo.jpk import v7m as jpk_v7m
from eliczydlo.jpk.bramka import TrybAutoryzacji, WynikWysylkiJPK
from eliczydlo.rejestr_vat import model as rv_model
from eliczydlo.uslugi import oss as uslugi_oss
from eliczydlo.uslugi import rozliczenie as uslugi_rozliczenie
from eliczydlo.uslugi import rachunek_vat as uslugi_rachunek_vat
from eliczydlo.uslugi import ksiegi_dokumenty as uslugi_ksiegi_dokumenty
from eliczydlo.uslugi import vat_spolki as uslugi_vat_spolki
from eliczydlo.uslugi import zwolnienie_vat as uslugi_zwolnienie_vat
from eliczydlo.faktury import wystaw as faktury_wystaw
from eliczydlo.ksef.rozstrzygnij import warunek_zamkniety_bez_proby
from eliczydlo.podatki import korekta as podatki_korekta
from eliczydlo.podatki import maly_podatnik as podatki_maly
from eliczydlo.podatki import postepowania as podatki_postepowania
from eliczydlo.rejestr_vat import model as rv_model
from eliczydlo.podatki import profil as podatki_profil
from eliczydlo.podatki import vat_kasowy as podatki_vat_kasowy
from eliczydlo.uslugi.wejscie import operacja

#: Napis przy każdym wyniku z bramki testowej MF: podgląd UPO, wynik wysyłki,
#: ostrzeżenie CLI i potwierdzenie w oknie. Wysyłka testowa nie składa
#: deklaracji, więc każdy wynik z tej bramki mówi to wprost.
UWAGA_SRODOWISKO_TEST = (
    "Środowisko TEST, bez mocy złożenia: wysyłka poszła na bramkę testową MF. "
    "Plik nie jest złożeniem deklaracji JPK_V7M."
)
UWAGA_SRODOWISKO_PROD = (
    "Środowisko PROD: wysyłka składa deklarację JPK_V7M w urzędzie przez bramkę "
    "produkcyjną MF. Skutek jest nieodwracalny."
)
#: Nazwa pozycji „podatek naliczony” w widoku miesiąca podatnika kwartalnego: okno i strona pokazują ją tym samym
#: napisem. Bez nadwyżki z poprzedniego kwartału, bo ta należy do deklaracji kwartalnej, a nie do miesiąca.
NAZWA_NALICZONEGO_MIESIACA = "Podatek naliczony miesiąca (bez nadwyżki z poprzedniego kwartału)"


def srodowisko_wysylki_jpk(cfg: Konfiguracja) -> str:
    """Bramka, na którą idzie wysyłka JPK_V7M bez jawnego wyboru: `[jpk]
    srodowisko_domyslne`. Okno, strona i CLI biorĄ ją TU, a nie z `[ksef]` ani
    z paska KSeF, bo bramka e-Dokumenty MF to nie KSeF."""
    return cfg.jpk_srodowisko_domyslne


def ostrzezenie_zmiany_srodowiska_jpk(stare: str, nowe: str) -> str | None:
    """Ostrzeżenie dla jawnego `--srodowisko` przy `jpk wyslij`, albo `None`, gdy
    `nowe` jest środowiskiem, na które wysyłka i tak poszłaby bez flagi (`stare`).
    Tekst mówi o bramce MF: JPK nie ma mocy dokumentu KSeF."""
    if stare == nowe:
        return None
    return UWAGA_SRODOWISKO_TEST if nowe == "test" else UWAGA_SRODOWISKO_PROD


def nazwa_xml_wysylki(okres: str, srodowisko: str, *, rodzaj: str = "JPK_V7M") -> str:
    """Nazwa pliku XML podawana bramce w `FileName` i w metadanych. Testowa wysyłka niesie
    znacznik `-TEST-` tak jak jej UPO, więc plik z bramki testowej nie wygląda na złożenie.
    Treść XML jest ta sama, zmienia się tylko nazwa. `rodzaj` to `JPK_V7M` albo `JPK_V7K`."""
    jpk_bramka.sprawdz_srodowisko(srodowisko)
    znacznik = "" if srodowisko == "prod" else "-TEST"
    return f"{rodzaj}_{okres}{znacznik}.xml"


def nazwa_upo(
    okres: str, srodowisko: str, *, rodzaj: str = "JPK_V7M", sufiks_korekty: str = "", numer: int = 1
) -> str:
    """Nazwa pliku UPO wysyłki. Testowe UPO niesie znacznik `-TEST-`, więc nie da się
    go pomylić z potwierdzeniem złożenia, a nie nadpisze UPO produkcyjnego za ten
    sam okres. UPO korekty niesie sufiks jej pliku XML (`_korekta`, `_korekta2`, ...),
    więc każda korekta tego okresu ma własne UPO i nie zajmuje miejsca UPO złożenia
    pierwotnego ani UPO poprzedniej korekty."""
    jpk_bramka.sprawdz_srodowisko(srodowisko)
    if numer > 1 and srodowisko == "prod":
        raise ValueError("numer UPO większy niż 1 dotyczy tylko wysyłki testowej")
    # Numer >1 to kolejna testowa wysyłka tego okresu. Nazwa nadal niesie `-TEST-`, więc
    # `przenies_stare_upo_testowe` jej nie rusza.
    if srodowisko == "prod":
        znacznik = ""
    else:
        znacznik = "-TEST" if numer == 1 else f"-TEST-{numer}"
    return f"{rodzaj}_{okres}{sufiks_korekty}{znacznik}-UPO.xml"


#: Tabela rejestru złożeń dla każdego rodzaju deklaracji. Nazwy są stałymi modułu,
#: więc trafiają do SQL bez ryzyka.
_TABELA_WYSYLKI_PO_RODZAJU: dict[str, str] = {
    "JPK_V7M": "jpk_v7m_wysylka",
    "JPK_V7K": "jpk_v7k_wysylka",
}


def _sufiks_korekty(sciezka_xml: Path) -> str:
    """Sufiks `_korekta`, `_korekta2`, ... z nazwy pliku XML korekty (generatory V7M i V7K),
    pusty dla złożenia pierwotnego. Plik korekty niesie numer, więc jej UPO dostaje własną
    nazwę także przy kolejnej korekcie tego samego okresu."""
    dopasowanie = re.search(r"_korekta\d*$", sciezka_xml.stem)
    return dopasowanie.group(0) if dopasowanie else ""


def _straz_pliku_upo(
    conn: sqlite3.Connection,
    cfg: Konfiguracja,
    okres: str,
    srodowisko: str,
    *,
    sufiks: str,
    rodzaj: str,
) -> str:
    """Odmowa wysyłki, zanim cokolwiek wyjdzie, gdy zapis UPO trafiłby w plik, który już
    istnieje, albo w plik wskazany przez wiersz tego samego okresu z INNEGO środowiska.
    UPO istniejącego pliku nie nadpisuje się nigdy: to dowód tego, co wróciło z bramki,
    a wysyłki nie da się cofnąć. Odmowa nie zostawia śladu w tabeli prób.

    Zwraca nazwę pliku UPO, na który zapisze się wysyłka. Testowa wysyłka tego samego okresu,
    która już zapisała UPO (wiersz wskazuje plik), dostaje kolejny numer, a poprzednie UPO zostaje
    bajt w bajt. Plik bez wiersza jest osierocony: nie wiadomo, czy wysyłka doszła, więc odmowa."""
    katalog = cfg.sciezka("biezace") / str(int(okres[:4])) / "jpk"
    tabela = _TABELA_WYSYLKI_PO_RODZAJU[rodzaj]
    numer = 1
    while True:
        nazwa = nazwa_upo(okres, srodowisko, rodzaj=rodzaj, sufiks_korekty=sufiks, numer=numer)
        # `sciezka_upo` zapisana jest bezwzględnie; dopasowanie po nazwie pliku nie zależy od
        # tego, jaką postać napisu ta ścieżka miała w chwili zapisu.
        cudzy = conn.execute(
            f"SELECT srodowisko FROM {tabela} "
            "WHERE okres = ? AND srodowisko <> ? AND sciezka_upo IS NOT NULL "
            "AND (sciezka_upo = ? OR sciezka_upo LIKE '%/' || ?) LIMIT 1",
            (okres, srodowisko, nazwa, nazwa),
        ).fetchone()
        if cudzy is not None:
            raise VatJpkError(
                f"Plik UPO {nazwa} jest już wskazany przez wysyłkę na bramkę "
                f"{cudzy[0]} za {okres}. Zapis UPO dla {srodowisko} nadpisałby to potwierdzenie "
                f"i jest odmawiany. Nie wysyłaj ponownie: sprawdź wiersz {tabela} i plik "
                "oraz wykonaj `jpk przenies-upo` (przeniesienie starego UPO testowego).",
                kod="jpk.upo_kolizja_srodowisk",
            )
        zapisany = conn.execute(
            f"SELECT 1 FROM {tabela} WHERE okres = ? AND srodowisko = ? AND sciezka_upo IS NOT NULL "
            "AND (sciezka_upo = ? OR sciezka_upo LIKE '%/' || ?) LIMIT 1",
            (okres, srodowisko, nazwa, nazwa),
        ).fetchone() is not None
        if not zapisany and not (katalog / nazwa).exists():
            return nazwa
        if srodowisko == "prod" or not zapisany:
            raise VatJpkError(
                f"Plik UPO {nazwa} już istnieje w {katalog}. Wysyłka nie poszła i żaden plik "
                "nie zostanie nadpisany. To UPO poprzedniej wysyłki tego okresu albo plik, którego "
                "rejestr wysyłek nie zna: sprawdź, czy tamta wysyłka doszła, zanim cokolwiek zrobisz.",
                kod="jpk.upo_istnieje",
            )
        numer += 1


@dataclass(frozen=True)
class WynikPrzeniesieniaUPO:
    #: (tabela wysyłki, id wiersza, stara ścieżka, nowa ścieżka) dla przeniesionych plików testowych.
    #: Id jest unikalne dopiero w parze z tabelą, bo V7M i V7K mają własne liczniki.
    przeniesione: tuple[tuple[str, int, str, str], ...]
    #: wiersze, które już wskazują plik z `-TEST-` (przebieg ponowny: nic do zrobienia).
    juz_przeniesione: int


def przenies_stare_upo_testowe(cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst) -> WynikPrzeniesieniaUPO:
    """Serwis: UPO z wysyłki testowej zapisane przed poprawką mają nazwę bez znacznika
    (`JPK_V7M_<okres>-UPO.xml` i `JPK_V7K_<okres>-UPO.xml`), tę samą co produkcyjne. Polecenie przenosi
    każdy taki plik na `..._<okres>-TEST-UPO.xml` i poprawia `sciezka_upo` w wierszu testowym, w tabeli
    V7M albo V7K zależnie od rodzaju pliku.

    Bezpieczne do ponownego uruchomienia: wiersz wskazujący już plik z `-TEST-` jest
    pomijany. Odmawia, gdy plik docelowy już istnieje (nic nie nadpisuje). Plik produkcyjny
    NIE jest ruszany: wiersz produkcyjny wskazuje tę samą nazwę, więc przenosi się tylko
    plik, na który patrzy wiersz `srodowisko='test'`, i tylko gdy nikt inny go nie wskazuje."""
    with operacja(conn, kontekst):
        conn.row_factory = sqlite3.Row
        wiersze: list[tuple[str, str, sqlite3.Row]] = []
        for rodzaj, tabela in _TABELA_WYSYLKI_PO_RODZAJU.items():
            for wiersz in conn.execute(
                f"SELECT id, okres, sciezka_upo FROM {tabela} "
                "WHERE srodowisko = 'test' AND sciezka_upo IS NOT NULL"
            ).fetchall():
                wiersze.append((rodzaj, tabela, wiersz))
        przeniesione: list[tuple[str, int, str, str]] = []
        juz = 0
        for rodzaj, tabela, wiersz in wiersze:
            stara = Path(wiersz["sciezka_upo"])
            if "-TEST-" in stara.name:
                juz += 1
                continue
            nowa = stara.with_name(nazwa_upo(wiersz["okres"], "test", rodzaj=rodzaj))
            # Plik wskazany też przez wiersz bramki prod (stare UPO testowe miało nazwę produkcyjną)
            # nie może się przenieść: zostawiłoby ten wiersz bez pliku.
            cudzy = conn.execute(
                f"SELECT srodowisko FROM {tabela} WHERE id <> ? AND srodowisko <> 'test' "
                "AND (sciezka_upo = ? OR sciezka_upo LIKE '%/' || ?) LIMIT 1",
                (wiersz["id"], str(stara), stara.name),
            ).fetchone()
            if cudzy is not None:
                raise VatJpkError(
                    f"Plik UPO {stara.name} wskazuje też wiersz bramki {cudzy[0]} za {wiersz['okres']}. "
                    "Przeniesienie zostawiłoby ten wiersz bez pliku, więc odmawiam. Sprawdź wiersze "
                    f"{tabela} i pliki UPO ręcznie.",
                    kod="jpk.upo_kolizja_srodowisk",
                )
            if stara.exists():
                if nowa.exists():
                    raise VatJpkError(
                        f"Plik {nowa} już istnieje — przeniesienie UPO testowego za {wiersz['okres']} "
                        "odmawia, żeby nie nadpisać cudzego potwierdzenia. Sprawdź oba pliki ręcznie.",
                        kod="jpk.upo_przeniesienie_kolizja",
                    )
                # Plik dostaje nową nazwę przez przeniesienie (zachowuje bajty). Wiersz zmienia się dopiero
                # potem, więc przerwanie w połowie zostawia plik pod nową nazwą i wiersz ze starą.
                stara.replace(nowa)
            elif not nowa.exists():
                raise VatJpkError(
                    f"Brak pliku UPO testowego {stara} (wiersz {tabela} id={wiersz['id']}).",
                    kod="jpk.upo_przeniesienie_brak_pliku",
                )
            # Plik już pod nową nazwą: poprzednie uruchomienie przerwało się po `replace`, przed
            # UPDATE. Wtedy tylko wiersz dostaje brakującą ścieżkę; odmowa wstrzymałaby całą naprawę.
            with transakcja(conn):
                conn.execute(
                    f"UPDATE {tabela} SET sciezka_upo = ? WHERE id = ?",
                    (str(nowa), wiersz["id"]),
                )
                dziennik.zapisz(
                    conn,
                    operacja="jpk_upo_przeniesione",
                    encja=tabela,
                    encja_id=wiersz["id"],
                    dane_przed={"sciezka_upo": str(stara)},
                    dane_po={"sciezka_upo": str(nowa), "okres": wiersz["okres"]},
                )
            przeniesione.append((tabela, wiersz["id"], str(stara), str(nowa)))
    return WynikPrzeniesieniaUPO(przeniesione=tuple(przeniesione), juz_przeniesione=juz)


def zamknij_probe(
    conn: sqlite3.Connection,
    okres: str,
    srodowisko: str,
    *,
    numer_referencyjny: str,
    kontekst: Kontekst,
    rodzaj: str | None = None,
) -> int:
    """Serwis: zamyka nierozstrzygniętą próbę wysyłki za `okres` na bramkę `srodowisko` według tego,
    jak rozstrzygnął ją urząd, sprawdzone przez operatora w e-Urzędzie Skarbowym.

    `numer_referencyjny` podany (po przycięciu) znaczy, że urząd deklarację PRZYJĘŁ pod tym numerem:
    wynik próby `wyslane` z numerem jako dowodem przyjęcia, a w tej samej transakcji wiersz przyjętej wysyłki
    w rejestrze złożeń (`jpk_v7m_wysylka` albo `jpk_v7k_wysylka`, status `przetworzone`), bo tylko tam czyta złożenia `v_zlozenie`. Pusty znaczy, że deklaracji za
    `okres` w urzędzie NIE MA: wynik `odrzucone`. Bez rozstrzygnięcia próba blokuje każdą kolejną
    wysyłkę za okres i środowisko, a zamknięcie bez sprawdzenia mogłoby dać drugą deklarację.
    Zapis w dzienniku niesie treść pierwotnej próby, żeby ślad nie został nadpisany. `rodzaj` (`JPK_V7M`
    albo `JPK_V7K`) jest wymagany, gdy za okres są dwie nierozstrzygnięte próby. Zwraca id zamkniętej próby."""
    numer = numer_referencyjny.strip()
    wynik = "wyslane" if numer else "odrzucone"
    with operacja(conn, kontekst):
        with transakcja(conn):
            # Miesięczny i kwartalny plik mają osobne tabele prób; wybiera je rodzaj, a bez niego odmowa,
            # gdy są dwie otwarte.
            tabele, wiersz = _otwarta_proba(conn, okres, srodowisko, rodzaj=rodzaj)
            proba_id = int(wiersz["id"])
            zamknieto = conn.execute(
                f"UPDATE {tabele.proba} SET zakonczono_ts = "
                "strftime('%Y-%m-%dT%H:%M:%fZ', 'now'), wynik = ?, numer_referencyjny = COALESCE(?, numer_referencyjny) "
                "WHERE id = ? AND zakonczono_ts IS NULL",
                (wynik, numer or None, proba_id),
            ).rowcount == 1
            if not zamknieto:
                raise VatJpkError(
                    f"Próba wysyłki za {okres} na bramkę {srodowisko} została zamknięta w międzyczasie. "
                    "Nic nie zapisano.",
                    kod="jpk.proba_juz_zamknieta",
                )
            wysylka_id: int | None = None
            if numer:
                # Przyjęta deklaracja idzie do rejestru złożeń we właściwej tabeli, w tej samej transakcji co
                # zamknięcie próby: `v_zlozenie` czyta tylko ten rejestr i za przyjęte uznaje `przetworzone`.
                # P_51, skrót i moment wysyłki bierze się z próby, czyli z pliku, który poszedł do urzędu. Próba
                # sprzed zapisu tych danych daje NULL: program nie zgaduje ich z pliku ani z deklaracji.
                kursor_wysylki = conn.execute(
                    f"INSERT INTO {tabele.wysylka} (okres, tryb_autoryzacji, srodowisko, status, numer_referencyjny, "
                    "skrot_pliku, p_51_do_zaplaty, wyslano_ts) "
                    f"SELECT okres, tryb_autoryzacji, srodowisko, 'przetworzone', ?, skrot_pliku, p_51_do_zaplaty, "
                    f"rozpoczeto_ts FROM {tabele.proba} WHERE id = ?",
                    (numer, proba_id),
                )
                wysylka_id = wymagany_lastrowid(kursor_wysylki)
                potwierdzenie = (
                    f"operator sprawdził w e-Urzędzie Skarbowym, że deklaracja jest przyjęta, numer referencyjny {numer}"
                )
            else:
                potwierdzenie = "operator sprawdził w e-Urzędzie Skarbowym, że deklaracja nie jest zarejestrowana"
            dziennik.zapisz(
                conn,
                operacja="jpk_proba_zamknieta_recznie",
                encja=tabele.proba,
                encja_id=proba_id,
                dane_przed={
                    "okres": okres,
                    "srodowisko": srodowisko,
                    "szczegoly": wiersz["szczegoly"],
                },
                dane_po={
                    "wynik": wynik,
                    "numer_referencyjny": numer,
                    "potwierdzenie": potwierdzenie,
                    "wysylka_id": wysylka_id,
                },
            )
    return proba_id


def ustaw_nadwyzke_otwarcia(
    cfg: Konfiguracja, conn: sqlite3.Connection, okres: str, kwota: str, *, kontekst: Kontekst
) -> Decimal | None:
    """Serwis: zapisuje P_39 za `okres` wpisane przez człowieka z deklaracji złożonej poza programem (także zero).
    Ta sama funkcja co okno, strona i `jpk nadwyzka-otwarcia`. Wpis nie zmienia kwoty, którą urząd już przyjął:
    gdy za okres poprzedni przyjęty plik jest czytelny i nie ma po nim złożenia poza programem, odmawia przed zapisem
    (`jpk.nadwyzka_z_pliku`). Okres poprzedni liczy ta sama reguła co generator (`jpk.dane.okres_poprzedni_deklaracji`).
    Zwraca poprzednio wpisaną kwotę albo None."""
    wartosc = parsuj_kwote(kwota)
    poprzedni = jpk_dane.okres_poprzedni_deklaracji(conn, okres, cfg.data_rozpoczecia)
    with operacja(conn, kontekst):
        with transakcja(conn):
            przyjety = jpk_dane.przyjety_plik_poprzedniego(conn, cfg, poprzedni)
            if przyjety is not None and przyjety.liczy_sie and przyjety.pola is not None:
                p_62 = przyjety.pola.get("P_62", Decimal("0"))
                raise NieprawidloweDaneError(
                    f"Za {poprzedni} urząd przyjął plik z P_62 = {formatuj_kwote(p_62)} zł. Nadwyżka za {okres} "
                    "idzie z tego pliku, nie z wpisu. Wpis możliwy dopiero po przyjętej korekcie złożonej poza programem.",
                    kod="jpk.nadwyzka_z_pliku",
                )
            poprzednia = jpk_dane.nadwyzka_otwarcia(conn, okres)
            jpk_dane.zapisz_nadwyzke_otwarcia(conn, okres, wartosc)
            dziennik.zapisz(
                conn,
                operacja="jpk_nadwyzka_otwarcia_ustawiona",
                encja="jpk_nadwyzka_otwarcia",
                dane_przed={"okres": okres, "kwota": None if poprzednia is None else str(poprzednia)},
                dane_po={"okres": okres, "kwota": str(wartosc)},
            )
    return poprzednia


def _wymagaj_metody_kasowej_jpk(
    conn: sqlite3.Connection, cfg: Konfiguracja, okres: str, nazwa: str
) -> None:
    """Odmowa JPK za okres, w którym podatnik rozlicza się metodą kasową (art. 21 ust. 1
    ustawy o VAT) albo program nie zna tej odpowiedzi (art. 99 ust. 2). Wspólna dla V7M
    i V7K, bo oba pliki idą w tym samym przypadku."""
    dni = podatki_profil.dni_okresu(okres, cfg.data_rozpoczecia)
    metoda = podatki_profil.metoda_kasowa_w_dniach(conn, dni)
    if metoda is True:
        # Metoda kasowa: JPK wychodzi z zapłat, o ile profil jest kwartalny i podatnik mały.
        try:
            podatki_vat_kasowy.wymagaj_metody_kasowej(
                conn, dni=dni, jpk=nazwa, od_dzialalnosci=cfg.data_rozpoczecia
            )
        except PodatkiError as blad:
            raise VatJpkError(
                f"JPK_{nazwa} za {okres} nie powstaje. {blad}",
                kod=f"jpk.{nazwa.lower()}_metoda_kasowa",
            ) from blad
        return
    zdanie = podatki_profil.komunikat_metody_kasowej(conn, metoda)
    if metoda is None and uslugi_ksiegi_dokumenty.prowadzi_ksiegi_handlowe(cfg):
        # Spółka: brak odpowiedzi o metodę kasową jest w kartotece, a rada podaje polecenie z datami wpisu,
        # które uzupełnia obie odpowiedzi naraz (zdanie profilu ma tylko symbole do podstawienia).
        zdanie = "Nie wiadomo, czy spółka rozlicza VAT metodą kasową (art. 21 ust. 1 ustawy o VAT). "
        zdanie += _co_uzupelnic(conn, cfg, f"JPK_{nazwa}", okres, kwartalna=nazwa == "V7K").rstrip("\n")
    if zdanie is not None:
        raise VatJpkError(
            f"JPK_{nazwa} za {okres} nie powstaje. {zdanie}",
            kod=f"jpk.{nazwa.lower()}_metoda_kasowa",
        )


def _wymagaj_progu_towarow_zal15(conn: sqlite3.Connection, cfg: Konfiguracja, okres: str) -> None:
    """Art. 99 ust. 3a pkt 2 ustawy o VAT: kwartalna metoda nie przysługuje, gdy w którymkolwiek miesiącu
    tego kwartału albo 4 poprzedzających kwartałów dostawy towarów z załącznika nr 15 przekroczyły
    50 000 zł netto. Przekroczenie w 1. albo 2. miesiącu kwartału zamyka kwartalne rozliczenia od tego
    kwartału, w 3. miesiącu od następnego (art. 99 ust. 3c). Dlatego okno zawsze kończy się na 2. miesiącu kwartału, do którego należy `okres`, a nie na samym `okres`: przekroczenie w sierpniu zamyka kwartał także dla pliku za lipiec, a 3. miesiąc (wrzesień) nie wchodzi, bo nie blokuje swojego kwartału. Okno to 4 poprzedzające kwartały i 2 miesiące: 14 miesięcy.
    Miesiąc dostawy to data sprzedaży, a bez niej data wystawienia, jak w rejestrze VAT. Korekta
    „przed i po” wchodzi ze znakiem minus. Pozycje bez oznaczenia rodzaju liczą się jak możliwe towary:
    program ich nie zgaduje."""
    naruszenie = jpk_v7k.naruszenie_progu_zal15(conn, okres)
    if naruszenie is None:
        return
    poczatek, koniec = jpk_v7k.okno_progu_zal15(okres)
    znaki = ",".join("?" * len(jpk_v7k.STATUSY_SPRZEDAZY_WYSTAWIONE))
    prog = jpk_v7k.PROG_TOWARY_ZAL15_NETTO
    od_kwartalu = jpk_v7k.opis_kwartalu(naruszenie.od_miesiaca)
    if naruszenie.pewne:
        raise VatJpkError(
            f"Metoda kwartalna nie przysługuje za {okres}: w miesiącu {naruszenie.miesiac} dostawy towarów "
            f"z załącznika nr 15 wyniosły {naruszenie.towary} zł netto, a próg to {prog} zł w żadnym miesiącu "
            "kwartału i 4 poprzedzających kwartałów (art. 99 ust. 3a pkt 2 ustawy o VAT, t.j. Dz.U. 2026 poz. 1263).\n"
            f"CO UZUPEŁNIĆ: {_miejsce_metody_jpk(cfg)} — ustaw częstotliwość JPK „miesięczna” od {od_kwartalu} "
            "i składaj JPK_V7M za okresy od tego kwartału.",
            kod="jpk.v7k_zal15_towary",
        )
    bez_rodzaju = conn.execute(
        "SELECT f.id, f.numer, p.lp FROM pozycja_faktury_sprzedazy AS p "
        "JOIN faktura_sprzedazy AS f ON f.id = p.faktura_id "
        f"WHERE p.zalacznik_15 = 1 AND p.towar_zal15 IS NULL AND f.status IN ({znaki}) "
        "AND substr(COALESCE(f.data_sprzedazy, f.data_wystawienia), 1, 7) BETWEEN ? AND ? "
        "ORDER BY f.id, p.lp",
        (*jpk_v7k.STATUSY_SPRZEDAZY_WYSTAWIONE, poczatek, koniec),
    ).fetchall()
    polecenia = "\n".join(
        f"  {numer}, pozycja {lp}: python -m eliczydlo faktury rodzaj-zal15 --faktura {faktura_id} "
        f"--lp {lp} --rodzaj <towar|usluga>"
        for faktura_id, numer, lp in bez_rodzaju
    )
    raise VatJpkError(
        f"Program nie może rozstrzygnąć metody kwartalnej za {okres}: w miesiącu {naruszenie.miesiac} pozycje "
        f"z załącznika nr 15 bez oznaczenia towar/usługa mają {naruszenie.nieznane} zł netto, a razem z towarami "
        f"{naruszenie.towary + naruszenie.nieznane} zł przekraczają próg {prog} zł (art. 99 ust. 3a pkt 2 ustawy "
        "o VAT, t.j. Dz.U. 2026 poz. 1263). Program nie zgaduje, które z nich są towarami.\n"
        f"CO UZUPEŁNIĆ: {_miejsce_metody_jpk(cfg)} — ustaw częstotliwość JPK „miesięczna” od {od_kwartalu} "
        "i składaj JPK_V7M za okresy od tego kwartału, albo oznacz rodzaj każdej pozycji poleceniem poniżej. "
        "Rodzaj podaje się też w formularzu, szablonie, planie albo kartotece, zanim faktura zostanie wystawiona.\n"
        f"Faktury z pozycją bez rodzaju w tym okresie:\n{polecenia}",
        kod="jpk.v7k_zal15_nieznany_rodzaj",
    )


def _miejsce_metody_jpk(cfg: Konfiguracja) -> str:
    """Ekran, na którym podmiot uzupełnia częstotliwość JPK i metodę kasową. Spółka z o.o. ma je
    w kartotece statusu VAT spółki (`uslugi.vat_spolki`), a JDG w profilu podatkowym."""
    if uslugi_ksiegi_dokumenty.prowadzi_ksiegi_handlowe(cfg):
        return "kartoteka statusu VAT spółki (CLI `vat-spolki ustal`, ekran „VAT i JPK”)"
    return "ekran kartoteki „Profile podatkowe”"


def _brak_obejmujacego(cfg: Konfiguracja, okres: str) -> str:
    """Początek odmowy, gdy żadne źródło nie rozstrzyga metody za `okres`: firma ma profil, spółka kartotekę statusu VAT."""
    if uslugi_ksiegi_dokumenty.prowadzi_ksiegi_handlowe(cfg):
        return f"Brak kartoteki statusu VAT spółki obejmującej cały okres {okres}"
    return f"Brak profilu podatkowego obejmującego cały okres {okres}"


def _zrodlo_dla_okresu(cfg: Konfiguracja, okres: str) -> str:
    """Podmiot źródła metody w odmowie o niezgodności rodzaju pliku z metodą: spółka kartoteka, firma profil."""
    if uslugi_ksiegi_dokumenty.prowadzi_ksiegi_handlowe(cfg):
        return f"Kartoteka statusu VAT spółki dla okresu {okres}"
    return f"Profil podatkowy dla okresu {okres}"


def _nie_rozstrzyga(cfg: Konfiguracja) -> str:
    """Powód, gdy źródło statusu VAT nie rozstrzyga okresu, a generator nie ma własnego powodu."""
    if uslugi_ksiegi_dokumenty.prowadzi_ksiegi_handlowe(cfg):
        return "kartoteka statusu VAT spółki nie rozstrzyga statusu VAT tego okresu"
    return "profil nie rozstrzyga statusu VAT tego okresu"


def _co_uzupelnic(
    conn: sqlite3.Connection, cfg: Konfiguracja, nazwa: str, okres: str, *, kwartalna: bool
) -> str:
    """Zdanie „CO UZUPEŁNIĆ” odmowy JPK za `nazwa` (V7M albo V7K). Spółka dostaje radę z kartoteki statusu VAT
    (`uslugi.vat_spolki.rada_metody_jpk`), bo nie ma profilu podatkowego; JDG wskazuje swój profil."""
    if uslugi_ksiegi_dokumenty.prowadzi_ksiegi_handlowe(cfg):
        pierwszy, ostatni = uslugi_vat_spolki.zakres_jpk(
            okres, kwartalna=kwartalna, od_dzialalnosci=cfg.data_rozpoczecia
        )
        return (
            "CO UZUPEŁNIĆ: "
            + uslugi_vat_spolki.rada_metody_jpk(cfg, conn, pierwszy=pierwszy, ostatni=ostatni, nazwa=nazwa)
            + "\n"
        )
    czestotliwosc = " „kwartalna”" if kwartalna else ""
    return (
        "CO UZUPEŁNIĆ: ekran kartoteki „Profile podatkowe” — dodaj wpis czynnego podatnika VAT "
        f"z częstotliwością JPK{czestotliwosc}, obejmujący ten okres, po czym wygeneruj {nazwa} ponownie.\n"
    )


def _rada_braku_wpisu(
    conn: sqlite3.Connection, cfg: Konfiguracja, nazwa: str, okres: str, *, kwartalna: bool, powod: str
) -> str:
    """Rada dla spółki, gdy kartoteka nie obejmuje okresu, a dane nie dają powodu (art. 89a i 89b nie wchodzą). Samo zdanie
    odmowy nie mówi, który wpis dodać. JDG dostaje tylko zdanie odmowy, bo tekst firmy zostaje bez zmian."""
    if powod or not uslugi_ksiegi_dokumenty.prowadzi_ksiegi_handlowe(cfg):
        return ""
    return "\n" + _co_uzupelnic(conn, cfg, nazwa, okres, kwartalna=kwartalna)


def _wymagaj_metody_kwartalnej(
    conn: sqlite3.Connection, cfg: Konfiguracja, okres: str
) -> None:
    """Brama metody podatnika na wejściu do generatora i wysyłki JPK_V7K:
    odmowa, gdy profil podatkowy nie pozwala ROZSTRZYGNĄĆ metody (`None`
    tri-stanu — program nie zgaduje) albo rozstrzyga ją na MIESIĘCZNĄ
    (`False`), bo kwartalne deklaracje przysługują tylko małemu podatnikowi,
    który zawiadomił naczelnika urzędu skarbowego najpóźniej do 25. dnia
    drugiego miesiąca kwartału, za który po raz pierwszy idzie deklaracja
    kwartalna (art. 99 ust. 3 ustawy o VAT, t.j. Dz.U. 2026 poz. 1263).

    Komunikat o braku profilu nazywa to, co uzupełnić (reguła twarda 5),
    a odmowa przy metodyce miesięcznej wskazuje tor V7M — obie idą PRZED
    odczytem pliku i wierszem próby, bo nic jeszcze nie wyszło."""
    dotyczy, powod_nieustalone = podatki_profil.jpk_dotyczy_okresu_z_powodem(cfg, conn, okres, cfg.data_rozpoczecia)
    if dotyczy is None:
        dopisek = _rada_braku_wpisu(conn, cfg, "JPK_V7K", okres, kwartalna=True, powod=powod_nieustalone)
        raise VatJpkError(
            f"JPK_V7K za {okres} nie da się wygenerować: "
            f"{powod_nieustalone or _nie_rozstrzyga(cfg)}{dopisek}",
            kod="jpk.v7k_nieustalony",
        )
    if dotyczy is False:
        raise VatJpkError(
            f"{uslugi_ksiegi_dokumenty.tekst_vat_nie_dotyczy(cfg)} JPK_V7K za {okres} nie powstaje.",
            kod="jpk.v7k_vat_nie_dotyczy",
        )
    _wymagaj_metody_kasowej_jpk(conn, cfg, okres, "V7K")
    metoda = podatki_profil.jpk_kwartalny(conn, okres, cfg.data_rozpoczecia)
    if metoda is None:
        raise VatJpkError(
            f"{_brak_obejmujacego(cfg, okres)} — program nie "
            "może rozstrzygnąć metody (miesięczna albo kwartalna, art. 99 ust. 2 i 3 "
            "ustawy o VAT, t.j. Dz.U. 2026 poz. 1263).\n"
            + _co_uzupelnic(conn, cfg, "JPK_V7K", okres, kwartalna=True)
            + podatki_profil.ZDANIE_O_ZMIANIE_METODY,
            kod="jpk.v7k_brak_profilu",
        )
    if not metoda:
        raise VatJpkError(
            f"{_zrodlo_dla_okresu(cfg, okres)} mówi „miesięczna” — deklaracje "
            "kwartalne JPK_V7K nie przysługują (art. 99 ust. 3 ustawy o VAT, t.j. "
            "Dz.U. 2026 poz. 1263: kwartalne okresy tylko po zawiadomieniu "
            "naczelnika urzędu skarbowego, najpóźniej do 25. dnia drugiego "
            "miesiąca kwartału, za który będzie po raz pierwszy złożona kwartalna "
            "deklaracja).\n"
            f"Za ten okres program składa JPK_V7M: `jpk v7m --okres {okres}` albo "
            "przycisk „Generuj JPK_V7M”.",
            kod="jpk.v7k_metoda_miesieczna",
        )
    _wymagaj_progu_towarow_zal15(conn, cfg, okres)


def _wymagaj_metody_miesiecznej(
    conn: sqlite3.Connection, cfg: Konfiguracja, okres: str
) -> None:
    """Brama JPK_V7M na wejściu do generatora i wysyłki: odpowiednik
    `_wymagaj_metody_kwartalnej` dla miesięcznego toru. Odmawia w każdym
    stanie, w którym program nie wie, że za `okres` JPK_V7M jest właściwy:
    `False` z `jpk_dotyczy_okresu` (VAT nie dotyczy: zwolniony albo
    niezarejestrowany), `None` z `jpk_kwartalny` (metody nie da się rozstrzygnąć),
    a także `True` (kwartalnik składa JPK_V7K, a nie V7M). Stan jest z okresu, nie
    z bieżącego dnia: status z dzisiaj nie może przepuścić V7M za okres, którego
    profil był inny (art. 99 ust. 2 i 3 ustawy o VAT)."""
    dotyczy, powod_nieustalone = podatki_profil.jpk_dotyczy_okresu_z_powodem(cfg, conn, okres, cfg.data_rozpoczecia)
    if dotyczy is None:
        dopisek = _rada_braku_wpisu(conn, cfg, "JPK_V7M", okres, kwartalna=False, powod=powod_nieustalone)
        raise VatJpkError(
            f"JPK_V7M za {okres} nie da się wygenerować: "
            f"{powod_nieustalone or _nie_rozstrzyga(cfg)}{dopisek}",
            kod="jpk.v7m_nieustalony",
        )
    if dotyczy is False:
        raise VatJpkError(
            f"{uslugi_ksiegi_dokumenty.tekst_vat_nie_dotyczy(cfg)} JPK_V7M za {okres} nie powstaje.",
            kod="jpk.v7m_vat_nie_dotyczy",
        )
    _wymagaj_metody_kasowej_jpk(conn, cfg, okres, "V7M")
    metoda = podatki_profil.jpk_kwartalny(conn, okres, cfg.data_rozpoczecia)
    if metoda is None:
        raise VatJpkError(
            f"{_brak_obejmujacego(cfg, okres)} — program nie "
            "może rozstrzygnąć metody (miesięczna albo kwartalna, art. 99 ust. 2 i 3 "
            "ustawy o VAT, t.j. Dz.U. 2026 poz. 1263).\n"
            + _co_uzupelnic(conn, cfg, "JPK_V7M", okres, kwartalna=False)
            + podatki_profil.ZDANIE_O_ZMIANIE_METODY,
            kod="jpk.v7m_brak_profilu",
        )
    if metoda:
        raise VatJpkError(
            f"{_zrodlo_dla_okresu(cfg, okres)} mówi „kwartalna” — za ten okres "
            "program składa JPK_V7K, a nie JPK_V7M (art. 99 ust. 2 i 3 ustawy o VAT, "
            "t.j. Dz.U. 2026 poz. 1263). Użyj `jpk v7k --okres` albo przycisku "
            "„Generuj JPK_V7K” w oknie VAT i JPK albo „Podgląd JPK_V7K i zapis” na stronie.",
            kod="jpk.v7m_metoda_kwartalna",
        )


def _wymagaj_zastapienia_odrzuconych(conn: sqlite3.Connection, okres_od: str, okres_do: str) -> None:
    """Brama okresu na wejściu do generatora i wysyłki JPK_V7M/V7K.

    Odrzucona faktura sprzedaży blokuje JPK, gdy jej wiersz rejestru VAT leży w `[okres_od, okres_do]` i nikt jej nie
    zastąpił. Dotyczy tylko faktur wystawionych offline (`tryb_wystawienia = 'offline'`, każdy przypadek): ujęcie
    w KPiR i rejestrze powstało przy wystawieniu, a dosyłka je odrzuciła, więc sprzedaż zniknie z pliku. Faktura
    online odrzucona od razu nie weszła do obrotu, nie ma wiersza rejestru i nie blokuje. Szkic offline zamknięty bez
    próby wysyłki też nie był w obiegu (nie wyszedł do KSeF, nie ma ujęcia do zdjęcia), więc nie blokuje.

    Okres to miesiąc, w którym zasilanie wpisałoby fakturę do rejestru (`rv_model.okres_sprzedazy`). Dla V7M
    `okres_od == okres_do`, dla V7K kwartał, bo kwartalny plik obejmuje wszystkie trzy miesiące.

    Zastępstwo: faktura przyjęta przez KSeF (`przyjeta`), której `zastepuje_fakture_id` wskazuje odrzuconą. Wysłana,
    czekająca na odpowiedź i offline bez numeru nie zastępują, bo nie wiadomo, czy wejdą do obrotu. Łańcuch idzie
    w górę jak w `faktury.wystaw.lancuch_odrzuconych`: zastępcza, którą też odrzucono, nie zastępuje, a zastępstwo
    przyjęte na końcu łańcucha zastępuje wszystkie jego ogniwa. Odmowa podaje numery i polecenie
    `faktury wystaw --zastepuje NUMER`, bez zgadywania skutku."""
    zastapione: set[int] = set()
    for (zastepuje_id,) in conn.execute(
        "SELECT zastepuje_fakture_id FROM faktura_sprzedazy "
        "WHERE status = 'przyjeta' AND zastepuje_fakture_id IS NOT NULL"
    ).fetchall():
        zastapione.update(faktury_wystaw.lancuch_odrzuconych(conn, zastepuje_id))

    kandydaci = conn.execute(
        "SELECT id, numer, data_wystawienia FROM faktura_sprzedazy "
        "WHERE status = 'odrzucona' AND tryb_wystawienia = 'offline' "
        f"AND NOT {warunek_zamkniety_bez_proby('faktura_sprzedazy.id')} ORDER BY id"
    ).fetchall()
    rzedy: list[str] = []
    for id_faktury, numer, data_wystawienia in kandydaci:
        if id_faktury in zastapione:
            continue
        if data_wystawienia is None:
            raise VatJpkError(
                f"Faktura {numer} odrzucona przez KSeF nie ma daty wystawienia, z której liczy się okres VAT, "
                "więc program nie ustala, do którego JPK należy. Popraw dane faktury przed wygenerowaniem JPK.",
                kod="jpk.odrzucona_bez_daty",
            )
        if okres_od <= rv_model.okres_sprzedazy(conn, id_faktury) <= okres_do:
            rzedy.append(numer)
    if not rzedy:
        return
    opis = okres_od if okres_od == okres_do else f"{okres_od}–{okres_do}"
    raise VatJpkError(
        f"Za {opis} jest odrzucona przez KSeF faktura bez zastępstwa (offline, odrzucone przy dosyłce, "
        f"była w obiegu): {', '.join(rzedy)}. JPK za ten okres nie powstaje, bo sprzedaż zniknęłaby z deklaracji "
        "bez wyjaśnienia.\n"
        "CO ZROBIĆ: wystaw poprawioną fakturę z `eliczydlo faktury wystaw --zastepuje NUMER` dla każdej z nich, "
        "potem wygeneruj JPK ponownie.",
        kod="jpk.odrzucona_bez_zastepstwa",
    )


def _wymagaj_numerow_ksef(conn: sqlite3.Connection, sprzedaz: Sequence[jpk_dane.WierszSprzedazy]) -> None:
    """Brama JPK_V7M/V7K: faktura sprzedaży, której wiersz wchodzi do TEGO pliku, jest wysłana do KSeF bez numeru KSeF.

    `sprzedaz` to wiersze z `jpk.dane.zbierz` albo `zbierz_kwartal`, czyli dokładnie to, co plik niesie. Okres
    rejestru tego nie rozstrzyga: metoda kasowa wpuszcza fakturę w miesiącu zapłaty, a eksport w okresie wykazania.
    Faktura bez numeru KSeF nie ma właściwego znacznika dowodu (zależy od trybu i przypadku), więc plik się nie
    tworzy, a komunikat podaje numery faktur i drogę wyjścia. Program nie zgaduje numeru ani znacznika."""
    if not sprzedaz:
        return
    numery_wiersza = {w.faktura_sprzedazy_id for w in sprzedaz if w.faktura_sprzedazy_id is not None}
    if not numery_wiersza:
        return
    marki = ",".join("?" * len(numery_wiersza))
    rzedy = conn.execute(
        f"SELECT id, numer, tryb_wystawienia FROM faktura_sprzedazy WHERE id IN ({marki}) "
        "AND status = 'wyslana' AND nr_ksef IS NULL ORDER BY id",
        tuple(sorted(numery_wiersza)),
    ).fetchall()
    if not rzedy:
        return
    # Bez numeru KSeF wiersz idzie znacznikiem zależnym od trybu (OFF, BFK albo DI), więc zdanie o BFK nie jest
    # prawdą dla każdej faktury. Program nie zgaduje znacznika: mówi tylko, że numer trzeba ustalić.
    lista = ", ".join(f"{numer} (id {id_faktury})" for id_faktury, numer, _ in rzedy)
    raise NieprawidloweDaneError(
        f"W pliku jest faktura sprzedaży wysłana do KSeF bez numeru KSeF: {lista}. "
        "Plik nie powstaje, dopóki numer nie jest znany: program nie wpisze go za KSeF ani nie zgaduje znacznika dowodu. "
        "CO ZROBIĆ: uruchom `ksef pull`, który pobierze numer z sesji, a potem wygeneruj JPK ponownie. "
        "Jeśli pobranie numeru nie pomoże, wpisz numer przepisany z aplikacji KSeF dla każdej faktury z listy: "
        "`ksef wpisz-numer --faktura-id ID --nr-ksef NUMER`, a potem wygeneruj JPK ponownie.",
        kod="jpk.brak_numeru_ksef",
    )


def _sprzedaz_pliku_v7m(conn: sqlite3.Connection, cfg: Konfiguracja, okres: str, zwrot_termin: str | None) -> tuple[jpk_dane.WierszSprzedazy, ...]:
    """Wiersze sprzedaży, które wejdą do pliku JPK_V7M za `okres`: ten sam odczyt co `jpk.dane.zbierz`."""
    korekty = uslugi_zwolnienie_vat.korekty_zakupu(cfg, conn, okres)
    return jpk_dane.zbierz(conn, okres, cfg=cfg, korekty=korekty, zwrot_termin=zwrot_termin).sprzedaz


def _sprzedaz_pliku_v7k(conn: sqlite3.Connection, cfg: Konfiguracja, okres: str, zwrot_termin: str | None) -> tuple[jpk_dane.WierszSprzedazy, ...]:
    """Wiersze sprzedaży, które wejdą do pliku JPK_V7K za `okres`: ten sam odczyt co `jpk.dane.zbierz_kwartal`.
    Plik niesie ewidencję swojego miesiąca (`miesiac`), a deklaracja za ostatni miesiąc kwartału także wiersze
    całego kwartału (`kwartal_dane`), z których liczy P_xx. Faktura wchodzi do pliku, gdy jest w którymkolwiek z nich."""
    korekty = uslugi_zwolnienie_vat.korekty_kwartalu(cfg, conn, okres)
    dane = jpk_dane.zbierz_kwartal(conn, okres, cfg=cfg, korekty=korekty, zwrot_termin=zwrot_termin)
    if dane.z_deklaracja:
        return dane.miesiac.sprzedaz + dane.kwartal_dane.sprzedaz
    return dane.miesiac.sprzedaz


def _wymagaj_przeliczonych_wierszy_oss(conn: sqlite3.Connection, okres: str, miesiace: tuple[str, ...]) -> None:
    """Odmowa budowy i wysyłki JPK, gdy wiersze OSS za `miesiace` czekają na `oss przelicz-wiersze`
    (sprzed migracji 0343 albo po zmianie dat bez przeliczenia). Taki wiersz niesie w K_11 sprzedaż z procedury
    OSS, więc plik byłby zły bez ostrzeżenia. Wiersz za okres z już złożonym JPK albo z wysyłką bez
    wyniku nie czeka na przeliczenie: zostaje na liście korekty poza programem, więc nie blokuje. Lista jest ta sama
    co w `oss przelicz-wiersze` (`uslugi.oss.plan_przeliczenia`)."""
    zaleglosci = [
        zmiana
        for zmiana in uslugi_oss.plan_przeliczenia(conn, okresy=miesiace)
        if rv_model.powod_zamkniecia_okresu(conn, zmiana.okres) is None
    ]
    if not zaleglosci:
        return
    opis = "; ".join(f"{z.numer} ({z.okres}: {z.zamkniety or 'do przeliczenia'})" for z in zaleglosci)
    raise VatJpkError(
        f"Za okres {okres} są wiersze rejestru VAT OSS do przeliczenia: {opis}. "
        "Bez przeliczenia JPK wykazałby sprzedaż z procedury OSS w K_11. Uruchom `oss przelicz-wiersze`, "
        "potem wygeneruj JPK ponownie. Wiersz, którego nie da się zasilić, pokazuje powód.",
        kod="jpk.wiersze_oss_do_przeliczenia",
    )


def _miesiace_pliku_v7k(okres: str) -> tuple[str, ...]:
    """Miesiące, których ewidencję niesie JPK_V7K za `okres`. Plik za ostatni miesiąc kwartału (deklaracja) zbiera
    cały kwartał, a plik za miesiąc 1 albo 2 tylko swój miesiąc (`jpk.dane.zbierz_kwartal`). Wiersz OSS z późniejszego
    miesiąca tego kwartału nie zmienia więc tego pliku."""
    miesiace = jpk_dane._miesiace_kwartalu(okres)
    return miesiace if okres == miesiace[2] else (okres,)


#: Tabela próby wysyłki: jedna dla JPK_V7M, druga dla JPK_V7K. Nazwa trafia
#: do SQL, więc zbiór jest zamknięty w typie, a nie w ciągu znaków.
TabelaProby = Literal["proba_wysylki_jpk", "proba_wysylki_jpk_v7k"]


def nierozstrzygnieta_proba(
    conn: sqlite3.Connection,
    okres: str,
    srodowisko: str,
    *,
    tabela: TabelaProby = "proba_wysylki_jpk",
) -> sqlite3.Row | None:
    """Zwraca ostatnią próbę wysyłki bez zapisanego wyniku na bramce
    `srodowisko` ('test' albo 'prod'), albo `None`.

    Środowisko jest obowiązkowe i bez wartości domyślnej: próba przerwana na
    bramce testowej nic nie mówi o deklaracji w urzędzie, więc nie może
    blokować wysyłki produkcyjnej ani zamknięcia miesiąca (i odwrotnie).

    Wiersz bez `zakonczono_ts` powstaje, gdy proces przerwał się między
    zatwierdzeniem zamiaru wysyłki a powrotem z bramki — patrz migracja
    `0015_proba_wysylki_jpk.sql`. Kwartalny podatnik V7K ma osobną tabelę
    prób (`proba_wysylki_jpk_v7k`, migracja 0057) i czyta ją parametrem
    `tabela` — nazwa idzie tylko ze stałych tego modułu, nigdy z danych."""
    conn.row_factory = sqlite3.Row
    wiersz: sqlite3.Row | None = conn.execute(
        f"""
        SELECT * FROM {tabela}
        WHERE okres = ? AND srodowisko = ? AND zakonczono_ts IS NULL
        ORDER BY id DESC LIMIT 1
        """,
        (okres, srodowisko),
    ).fetchone()
    return wiersz


# Celowo nie ma tu funkcji zwracającej kwotę VAT do zapłaty jako gotowy
# napis. Żadne z trzech miejsc użycia tej kwoty (rozliczenie.py: karta
# VAT, suma „razem”, suma „pozostało do zapłaty"; podatki.py:
# `_pozycja_kwotowa`) nie mogłoby jej wołać: każde potrzebuje surowego
# `Decimal` do dalszej arytmetyki (sumowania, porównania `status`), a nie
# tylko do wyświetlenia. Wszystkie trzy formatują
# `dane_jpk.p_51_do_zaplaty` tym samym jednowierszowym wzorcem
# `f"{formatuj_kwote(x)} zł"`, którym formatują też PIT, składkę i
# wpłaty — identycznie jak wszystkie sąsiednie pola, bez wyjątku dla VAT-u.


def otwarte_proby_wysylki(
    conn: sqlite3.Connection, okres: str, srodowisko: str
) -> tuple[str, ...]:
    """Rodzaje JPK (`JPK_V7M`, `JPK_V7K`), których próba wysyłki za `okres` na bramkę `srodowisko`
    nie ma wyniku. Pusta krotka znaczy, że nic nie wisi. Okno czyta to przy pokazaniu okresu i po błędzie
    wysyłki: próba zostaje otwarta, gdy awaria nastąpiła po wysłaniu żądania, a sam wyjątek tego nie mówi."""
    rodzaje: list[str] = []
    if nierozstrzygnieta_proba(conn, okres, srodowisko) is not None:
        rodzaje.append("JPK_V7M")
    if nierozstrzygnieta_proba(conn, okres, srodowisko, tabela="proba_wysylki_jpk_v7k") is not None:
        rodzaje.append("JPK_V7K")
    return tuple(rodzaje)


@dataclass(frozen=True)
class WynikWysylkiIZapisu:
    okres: str
    srodowisko: str
    wynik: WynikWysylkiJPK
    status: str
    sciezka_upo: Path | None


#: Odmowa, gdy plik JPK na dysku nie zgadza się z obecnym stanem rejestrów. Tekst stoi w usłudze,
#: więc okno, strona i CLI pokazują to samo.
_PLIK_NIEAKTUALNY = (
    "Plik {rodzaj} za {okres} nie zgadza się z bieżącymi danymi: od generowania zmieniła się ewidencja, "
    "zwrot albo ustawienia podatnika. Nic nie wysłano. Wygeneruj {rodzaj} za {okres} jeszcze raz "
    "i sprawdź kwoty przed wysyłką."
)


def zwrot_zapisany_v7m(conn: sqlite3.Connection, okres: str) -> str | None:
    """Zwrot nadwyżki zapisany w deklaracji JPK_V7M za `okres` (`jpk_v7m_deklaracja`). Potwierdzenie
    wysyłki i kontrola zgodności liczą z tego samego zwrotu, który poszedł do pliku. Brak wiersza albo
    plik bez zwrotu daje `None`."""
    wiersz = conn.execute(
        "SELECT zwrot_termin FROM jpk_v7m_deklaracja WHERE okres = ?", (okres,)
    ).fetchone()
    if wiersz is None:
        return None
    zwrot: str | None = wiersz[0]
    return zwrot


def zwrot_zapisany_v7k(conn: sqlite3.Connection, okres: str) -> str | None:
    """Zwrot nadwyżki zapisany w deklaracji JPK_V7K za `okres` (`jpk_v7k_deklaracja`). Ten sam zwrot
    idzie do potwierdzenia i do pliku, więc P_54 i P_62 na ekranie zgadzają się z plikiem."""
    wiersz = conn.execute(
        "SELECT zwrot_termin FROM jpk_v7k_deklaracja WHERE okres = ?", (okres,)
    ).fetchone()
    if wiersz is None:
        return None
    zwrot: str | None = wiersz[0]
    return zwrot


def _wymagaj_brak_zaleglego_zapisu(conn: sqlite3.Connection, sciezka: Path, rodzaj: str, okres: str) -> None:
    """Plik pod tą ścieżką jest starszy niż wpis dziennika, gdy jego nowa treść czeka w `plik_oczekujacy`
    (zapis po commicie nie udał się albo proces został ubity). Wysłanie wysłałoby poprzedni XML, więc odmowa
    stoi PRZED wierszem próby: `plik ponow` najpierw zapisuje oczekujące bajty."""
    if zalegly_zapis(conn, sciezka):
        raise VatJpkError(
            f"Plik {rodzaj} za {okres} ({sciezka}) ma nowszą wersję, która nie została zapisana na dysku. "
            "Nic nie wysłano. W Centrum systemu > Diagnostyka naciśnij „Zapisz zaległe pliki” (albo uruchom `eliczydlo plik ponow`), a potem wyślij deklarację ponownie.",
            kod="jpk.plik_zalegly_zapis",
        )


def _wymagaj_stawek_krajowych(odmowy: tuple[str, ...], okres: str, *, skutek: str) -> None:
    """Pliku nie ma, dopóki w danych okresu jest dostawa bez stawki krajowej albo z niepotwierdzoną: bez niej
    plik zaniża podatek należny, a program stawki nie zgaduje (art. 41 ust. 7a i art. 42 ust. 12 ustawy o VAT).
    Podgląd i rozliczenia czytają te same dane i działają dalej."""
    if odmowy:
        raise VatJpkError(
            f"Za {okres} nie można złożyć JPK: dostawy bez stawki krajowej albo z niepotwierdzoną stawką należą do "
            f"tego pliku. {skutek}. Uzupełnij:\n" + "\n".join(f"- {odmowa}" for odmowa in odmowy),
            kod="jpk.brak_stawki_krajowej",
        )


def _wymagaj_zgodnosci_pliku_v7m(
    cfg: Konfiguracja, conn: sqlite3.Connection, okres: str, xml_bytes: bytes
) -> None:
    """Plik JPK_V7M na dysku ma być tym, który dałby obecny stan rejestrów. Sprzedaż dopisana po
    generowaniu wyszłaby do urzędu w starej deklaracji (C119#1). Odmowa stoi PRZED wierszem próby:
    nic nie wyszło, więc nie zostaje ślad blokujący kolejne podejście. Dostawa bez stawki krajowej
    też odmawia: plik bez niej zgadza się z rejestrami, ale zaniża podatek."""
    # Kontrola zgodności odbudowuje XML z tych samych wierszy, więc nieprzeliczony wiersz OSS przechodzi ją bez zmian.
    # Odmowa stoi tu też, przed wierszem próby.
    _wymagaj_przeliczonych_wierszy_oss(conn, okres, (okres,))
    korekty = uslugi_zwolnienie_vat.korekty_zakupu(cfg, conn, okres)
    _wymagaj_stawek_krajowych(
        jpk_dane.zbierz(conn, okres, cfg=cfg, korekty=korekty).odmowy_pozycji, okres, skutek="Nic nie wysłano"
    )
    zwrot = zwrot_zapisany_v7m(conn, okres)
    oczekiwany = jpk_v7m.xml_okresu(
        conn,
        cfg,
        okres,
        korekty=korekty,
        data_wytworzenia=jpk_v7m.czas_wytworzenia_z_pliku(xml_bytes),
        zwrot_termin=zwrot,
        uzasadnienie=jpk_v7m.uzasadnienie_z_pliku(xml_bytes),
    )
    if oczekiwany != xml_bytes:
        raise VatJpkError(
            _PLIK_NIEAKTUALNY.format(rodzaj="JPK_V7M", okres=okres), kod="jpk.plik_nieaktualny"
        )


def _wymagaj_zgodnosci_pliku_v7k(
    cfg: Konfiguracja, conn: sqlite3.Connection, okres: str, xml_bytes: bytes
) -> None:
    """Odpowiednik `_wymagaj_zgodnosci_pliku_v7m` dla JPK_V7K (kwartalna deklaracja, ten sam powód)."""
    _wymagaj_przeliczonych_wierszy_oss(conn, okres, _miesiace_pliku_v7k(okres))
    korekty = uslugi_zwolnienie_vat.korekty_kwartalu(cfg, conn, okres)
    _wymagaj_stawek_krajowych(
        jpk_dane.zbierz_kwartal(conn, okres, cfg=cfg, korekty=korekty).odmowy_pliku, okres, skutek="Nic nie wysłano"
    )
    zwrot = zwrot_zapisany_v7k(conn, okres)
    oczekiwany = jpk_v7k.xml_kwartalu(
        conn,
        cfg,
        okres,
        korekty=korekty,
        data_wytworzenia=jpk_v7m.czas_wytworzenia_z_pliku(xml_bytes),
        zwrot_termin=zwrot,
        uzasadnienie=jpk_v7m.uzasadnienie_z_pliku(xml_bytes),
    )
    if oczekiwany != xml_bytes:
        raise VatJpkError(
            _PLIK_NIEAKTUALNY.format(rodzaj="JPK_V7K", okres=okres), kod="jpk.plik_nieaktualny"
        )


def _skrot_pliku(xml_bytes: bytes) -> str:
    """SHA-256 bajtów pliku tak, jak idą do bramki. Trafia do wiersza próby, a z niego do wiersza
    złożenia (w obu kolumna `skrot_pliku`)."""
    return hashlib.sha256(xml_bytes).hexdigest()


def _wymagaj_potwierdzonego_pliku(
    xml_bytes: bytes, oczekiwany_sha256: str | None, okres: str, *, z_podgladu: bool = False
) -> None:
    """Jedna odmowa dla wysyłki i zapisu z podglądu: plik na dysku ma skrót, który człowiek widział. Inny skrót
    znaczy, że plik zmienił się po pokazaniu. Porównanie nie rozróżnia wielkości liter i pomija spacje na brzegach.
    Odmowa stoi przed wierszem próby albo zapisu, więc nic nie wychodzi do urzędu ani nie zostaje na dysku.
    `None` to wysyłka bez potwierdzenia skrótem (CLI bez `--oczekiwany-sha256`). `z_podgladu` wybiera komunikat
    zapisu z podglądu."""
    if oczekiwany_sha256 is None:
        return
    if _skrot_pliku(xml_bytes) == oczekiwany_sha256.strip().lower():
        return
    if z_podgladu:
        raise VatJpkError(
            f"Dane za {okres} zmieniły się od podglądu. Nic nie zapisano. Pokaż podgląd jeszcze raz.",
            kod="jpk.podglad_nieaktualny",
        )
    raise VatJpkError(
        f"Plik za {okres} zmienił się od potwierdzenia. Nic nie wysłano. "
        "Sprawdź podgląd i potwierdź wysyłkę jeszcze raz.",
        kod="jpk.inny_plik_niz_potwierdzony",
    )


def skrot_wygenerowanego(conn: sqlite3.Connection, okres: str, *, rodzaj: str) -> str:
    """SHA-256 pliku wygenerowanego za `okres`: ten sam skrót, który wysyłka porówna z bajtami na dysku przed
    wysłaniem. Brak pliku albo nieczytelny plik to odmowa z komunikatem, nie pusty skrót. `rodzaj` (JPK_V7M albo
    JPK_V7K) wybiera tabelę deklaracji."""
    tabela = _TABELA_DEKLARACJI_PO_RODZAJU[rodzaj]
    conn.row_factory = sqlite3.Row
    wiersz = conn.execute(f"SELECT sciezka_xml FROM {tabela} WHERE okres = ?", (okres,)).fetchone()
    if wiersz is None:
        raise VatJpkError(
            f"Za okres {okres} nie ma wygenerowanego {rodzaj}. Najpierw zbuduj plik na ekranie VAT i JPK.",
            kod="jpk.brak_wygenerowanego",
        )
    try:
        return _skrot_pliku(Path(wiersz["sciezka_xml"]).read_bytes())
    except OSError as blad:
        raise _odmowa_braku_pliku(rodzaj, okres, wiersz["sciezka_xml"]) from blad


def _wymagaj_nowego_pliku(
    conn: sqlite3.Connection, okres: str, srodowisko: str, *, wysylka: str, skrot: str, rodzaj: str
) -> None:
    """Plik o tym skrócie, który bramka produkcyjna już przyjęła (`wyslane` albo `przetworzone`), nie
    idzie drugi raz: druga wysyłka tego samego pliku to druga deklaracja za ten sam okres w urzędzie (C098#8).
    Bramka testowa nie składa deklaracji (`UWAGA_SRODOWISKO_TEST`, widok `zlozenie` bierze tylko `prod`), więc
    tam ponowna wysyłka tego samego pliku nie jest odmawiana. Odmowa stoi PRZED wierszem próby, więc nic nie
    wychodzi i nie zostaje ślad blokujący."""
    if srodowisko != "prod":
        return
    wiersz = conn.execute(
        f"SELECT id FROM {wysylka} WHERE okres = ? AND srodowisko = ? AND skrot_pliku = ? "
        "AND status IN ('wyslane', 'przetworzone') LIMIT 1",
        (okres, srodowisko, skrot),
    ).fetchone()
    if wiersz is not None:
        raise VatJpkError(
            f"Ten plik {rodzaj} za {okres} został już przyjęty przez bramkę {srodowisko} "
            f"(wiersz {wysylka} id={wiersz[0]}). Nic nie wysłano: druga wysyłka tego samego pliku "
            "dałaby drugą deklarację w urzędzie. UPO tej wysyłki jest w podglądzie UPO.",
            kod="jpk.plik_juz_wyslany",
        )


@dataclass(frozen=True)
class _TabeleWysylki:
    """Tabele jednej drogi wysyłki: próba, rejestr złożeń, nazwa operacji w dzienniku
    i rodzaj pliku (do nazwy UPO i komunikatów)."""

    proba: TabelaProby
    wysylka: str
    operacja: str
    rodzaj: str


_TABELE_V7M = _TabeleWysylki("proba_wysylki_jpk", "jpk_v7m_wysylka", "wysylka_jpk_v7m", "JPK_V7M")
_TABELE_V7K = _TabeleWysylki("proba_wysylki_jpk_v7k", "jpk_v7k_wysylka", "wysylka_jpk_v7k", "JPK_V7K")


#: Wysyłka, której wynik jest nieznany (zerwane połączenie albo bramka nie zwróciła statusu na czas).
KOD_WYNIK_NIEZNANY = "jpk.wynik_nieznany"


def _polecenia_dopytania(okres: str, srodowisko: str) -> str:
    """Gotowe polecenia CLI: dopytanie bramki o wynik nierozstrzygniętej wysyłki albo zamknięcie próby.
    Komunikat o wyniku nieznanym i odmowa drugiej wysyłki podają je tym samym zdaniem."""
    return (
        "Gdy próba ma numer referencyjny, dopytaj "
        f"bramkę: `jpk dopytaj-status --okres {okres} --srodowisko {srodowisko}`. W przeciwnym razie sprawdź "
        "w e-Urzędzie, czy jest złożona za ten okres. Gdy jest, domknij próbę przez "
        f"`jpk zamknij-probe --okres {okres} --srodowisko {srodowisko} --przyjeta NUMER`; gdy nie ma, "
        f"przez `jpk zamknij-probe --okres {okres} --srodowisko {srodowisko} --potwierdzam-odrzucenie`. "
        "W oknie i na stronie to samo robią przyciski „Dopytaj bramkę o status wysyłki” "
        "i „Zamknij próbę wysyłki”."
    )


def _komunikat_wynik_nieznany(okres: str, srodowisko: str, blad: Exception) -> str:
    """Treść dla człowieka po wysyłce bez rozstrzygnięcia: deklaracja mogła dojść do urzędu, więc
    wysyłki nie wolno powtórzyć. Próba zostaje otwarta i kolejna wysyłka za ten okres jest zablokowana."""
    return (
        f"Wynik wysyłki JPK za {okres} jest nieznany ({type(blad).__name__}: {blad}). "
        "Deklaracja mogła dojść do urzędu. NIE wysyłaj jej ponownie. "
        f"{_polecenia_dopytania(okres, srodowisko)}"
    )


def _zapisz_numer_proby(
    conn: sqlite3.Connection, tabele: _TabeleWysylki, proba_id: int, numer: str
) -> None:
    """Numer referencyjny sesji zapisany w wierszu próby zaraz po InitUpload. Bez niego
    błąd transportu przy odpytywaniu zostawia otwartą próbę bez numeru, pod którym
    urząd przyjął dokument, a więc bez sposobu dopytania o wynik."""
    with transakcja(conn):
        conn.execute(
            f"UPDATE {tabele.proba} SET numer_referencyjny = ? WHERE id = ?",
            (numer, proba_id),
        )


def _zamknij_probe_po_bledzie(
    conn: sqlite3.Connection,
    blad: Exception,
    *,
    proba_id: int,
    okres: str,
    srodowisko: str,
    tryb_autoryzacji: TrybAutoryzacji,
    tabele: _TabeleWysylki,
) -> None:
    """Zapisuje skutek nieudanego żądania do bramki. Ten sam podział kodów dla V7M i V7K:
    - odmowa proxy przed FinishUpload (`KOD_PROXY_ODMOWA`), błąd InitUpload albo Put Blob przed
      FinishUpload (`KOD_NIE_ZGLOSZONO`) i jawne odrzucenie przez bramkę (`KOD_ODRZUCENIE`)
      zamykają próbę jako odrzuconą;
    - tylko jawne odrzucenie dostaje wiersz rejestru złożeń i wpis w dzienniku, bo
      bramka odpowiedziała decyzją;
    - duplikat (`KOD_DUPLIKAT`) zostawia próbę OTWARTĄ: urząd już ma tę deklarację,
      więc nie ma wiersza 'odrzucone', a treść urzędu idzie do `szczegoly`;
    - każdy inny błąd (`KOD_BRAMKA`, transport) zostawia próbę OTWARTĄ: deklaracja
      mogła dojść, więc nie wolno jej wysyłać na ślepo."""
    kod = blad.kod if isinstance(blad, VatJpkError) else None
    with transakcja(conn):
        conn.execute(
            f"UPDATE {tabele.proba} SET szczegoly = ? WHERE id = ?",
            (f"{nazwa_bledu(blad)}: {blad}", proba_id),
        )
        zamknieto = False
        if kod in (jpk_bramka.KOD_PROXY_ODMOWA, jpk_bramka.KOD_NIE_ZGLOSZONO, jpk_bramka.KOD_ODRZUCENIE):
            zamknieto = conn.execute(
                f"UPDATE {tabele.proba} SET zakonczono_ts = "
                "strftime('%Y-%m-%dT%H:%M:%fZ', 'now'), wynik = 'odrzucone' "
                "WHERE id = ? AND zakonczono_ts IS NULL",
                (proba_id,),
            ).rowcount == 1
        # Wiersz rejestru tylko z zamknięcia, które się udało: próba już zamknięta nie dostaje drugiego wiersza.
        if zamknieto and kod == jpk_bramka.KOD_ODRZUCENIE:
            conn.execute(
                f"INSERT INTO {tabele.wysylka} (okres, tryb_autoryzacji, srodowisko, status, komunikat_bledu) "
                "VALUES (?, ?, ?, 'odrzucone', ?)",
                (okres, tryb_autoryzacji, srodowisko, str(blad)),
            )
            dziennik.zapisz(
                conn,
                operacja=f"{tabele.operacja}.odrzucona",
                encja=tabele.wysylka,
                dane_po={"okres": okres, "srodowisko": srodowisko, "blad": str(blad)},
            )


def _wymagaj_nieprzyjetej_wysylki(
    conn: sqlite3.Connection,
    *,
    okres: str,
    srodowisko: str,
    tabela: str,
    sciezka_xml: Path,
    xml_bytes: bytes,
) -> str:
    """Odmowa ponownego wysłania deklaracji, którą bramka produkcyjna już przyjęła (C205#9).
    Zwraca skrót SHA-256 pliku, który zapisze się w próbie, więc odmowa stoi PRZED wierszem próby.

    Na testowej bramce ta reguła nic nie blokuje (testowa bramka nie składa deklaracji). Na produkcji złożenie
    pierwotne (plik bez `_korekta`) za okres z przyjętą wysyłką to druga deklaracja w urzędzie,
    więc odmowa niezależnie od treści. Korekta, której skrót jest już wśród przyjętych
    wysyłek, to ta sama wysyłka drugi raz."""
    skrot = _skrot_pliku(xml_bytes)
    if srodowisko != "prod":
        return skrot
    przyjete = [wiersz["skrot_pliku"] for wiersz in jpk_dane.przyjete_proby_programu(conn, okres, tabela)]
    if przyjete and _sufiks_korekty(sciezka_xml) == "":
        raise VatJpkError(
            f"Deklaracja za {okres} na bramkę prod została już przyjęta. Wysłanie złożenia "
            "pierwotnego drugi raz to druga deklaracja w urzędzie. Poprawioną deklarację wysyła się "
            "jako korektę: wygeneruj ją jeszcze raz i wyślij plik `_korekta`.",
            kod="jpk.juz_przyjeta",
        )
    if skrot in przyjete:
        raise VatJpkError(
            f"Ten sam plik za {okres} został już przyjęty przez bramkę prod. Ponowna wysyłka to "
            "druga deklaracja w urzędzie. Nic nie wysłano.",
            kod="jpk.plik_juz_wyslany",
        )
    return skrot


def wyslij_v7m_i_zapisz(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    okres: str,
    *,
    kontekst: Kontekst,
    srodowisko: str,
    tryb_autoryzacji: TrybAutoryzacji = "dane_autoryzujace",
    client: httpx.Client | None = None,
    oczekiwany_sha256: str | None = None,
) -> WynikWysylkiIZapisu:
    """Wysyła do e-bramki JPK_VAT XML już wygenerowany przez `jpk.v7m
    .generuj` dla `okres` i zapisuje wynik (`jpk_v7m_wysylka`, UPO na
    dysk gdy dostępne) — WYŁĄCZNIE po zewnętrznym, świadomym potwierdzeniu
    (operacja nieodwracalna, idzie do urzędu). Odrzucenie przez bramkę
    (`jpk.bramka`) jest też zapisywane jako wiersz
    'odrzucone' (audyt próby), po czym wyjątek propaguje się dalej BEZ
    zmiany typu. Odmowa proxy przed FinishUpload (`jpk.proxy_odmowa`) zamyka próbę
    jako 'odrzucone' bez wiersza `jpk_v7m_wysylka`; odmowa w odpytywaniu o status
    zostawia próbę otwartą, bo bramka mogła już przyjąć deklarację.

    ## Dlaczego wysyłka leży POZA transakcją

    Wysyłki do urzędu nie da się wycofać. Gdyby siedziała wewnątrz bloku
    `core.transakcja.transakcja`, awaria PO wysłaniu (padnięty zapis
    UPO, przerwany proces, wyjątek przy zapisie wiersza) wycofałaby bazę
    do stanu sprzed próby — i program nie wiedziałby, że deklaracja
    poszła do urzędu. Dokładnie ta luka („wysłane do KSeF, nieujęte w
    księdze") jest powodem powstania `core.transakcja`.

    Układ jest więc trzyczęściowy:

    1. KRÓTKA transakcja — odczyt ścieżki XML, odmowy przed sesją (środowisko,
       kwota przychodu i dane autoryzujące bramki, `jpk_bramka.sprawdz_przed_sesja`),
       sprawdzenie nierozstrzygniętej próby i zapis wiersza
       `proba_wysylki_jpk` (migracja 0015). Zatwierdzony ZANIM cokolwiek
       poleci do urzędu, więc proces zabity w locie zostawia wiersz bez
       `zakonczono_ts` — czyli jawne „wyszliśmy i nie wiemy".
    2. Poza jakąkolwiek transakcją — odczyt pliku i wywołanie bramki.
    3. KRÓTKA transakcja — zapis wyniku ('wyslane'/'przetworzone') i
       zamknięcie próby. UPO trafia na dysk przez `core.plik_wyniku`, czyli
       dopiero po commicie: plik UPO bez wiersza w bazie byłby
       dokumentem urzędowym, o którym program nic nie wie."""
    with operacja(conn, kontekst):
        with transakcja(conn):
            # Brama metody PRZED odczytem wiersza i próby: odmowa nie zostawia śladu,
            # a stan jest z okresu, nie z bieżącego statusu VAT.
            _wymagaj_metody_miesiecznej(conn, cfg, okres)
            _wymagaj_zastapienia_odrzuconych(conn, okres, okres)
            _wymagaj_numerow_ksef(conn, _sprzedaz_pliku_v7m(conn, cfg, okres, zwrot_zapisany_v7m(conn, okres)))
            conn.row_factory = sqlite3.Row
            wiersz = conn.execute(
                "SELECT sciezka_xml, p_51_do_zaplaty FROM jpk_v7m_deklaracja WHERE okres = ?", (okres,)
            ).fetchone()
            if wiersz is None:
                raise VatJpkError(
                    f"Brak wygenerowanego JPK_V7M za {okres} — wygeneruj go najpierw "
                    "(ekran „VAT i JPK”, przycisk „Generuj JPK_V7M”, albo `jpk v7m "
                    f"--okres {okres}` w CLI).", kod="jpk.brak_wygenerowanego"
                )
            sciezka_xml = Path(wiersz["sciezka_xml"])
            p_51 = wiersz["p_51_do_zaplaty"]

            # Odmowa nieznanego środowiska PRZED wierszem próby: odmowa nie
            # jest nierozstrzygniętą wysyłką — nic nie wyszło, więc nie wolno
            # zostawić po niej śladu blokującego kolejne podejście. Odczyt
            # adresu z configu tu w środku: brak wpisu `base_url_test` albo
            # `base_url_prod` to ta sama odmowa konfiguracji, na tym samym
            # miejscu (stan na ekranie to deklaracja, adres w configu jest
            # jej warunkiem).
            base_url = cfg.jpk_bramka_base_url(srodowisko)
            jpk_bramka.sprawdz_srodowisko(srodowisko)
            nazwa_upo_wysylki = _straz_pliku_upo(
                conn, cfg, okres, srodowisko, sufiks=_sufiks_korekty(sciezka_xml), rodzaj="JPK_V7M"
            )

            # Odmowa trybu autoryzacji niedostępnego dla tej formy prawnej
            # — w tym samym miejscu i z tego samego powodu, co
            # odmowa środowiska wyżej: nic nie wyszło, więc nie
            # wolno zostawić po tym wiersza próby, który zablokuje kolejne
            # podejście poprawnym trybem. Ta sama funkcja stoi jeszcze raz
            # na wejściu do `bramka.wyslij`, żeby żadna inna droga do
            # bramki nie omijała odmowy — dokładnie jak
            # `sprawdz_srodowisko`.
            jpk_bramka.sprawdz_tryb_autoryzacji(cfg, tryb_autoryzacji)
            # Wysyłka w danym środowisku jest możliwa tylko z oboma źródłami
            # MF: certyfikat klucza publicznego MF leży w pakiecie i czyta
            # się jako klucz RSA, a adres bramki jest w configu (odczyt
            # adresu wyżej odmawia jego braku). Brak źródła to odmowa
            # konfiguracji, która mówi, czego brakuje, i stoi PRZED wierszem
            # próby: nie jest nierozstrzygniętą wysyłką, a zostawiony ślad
            # blokowałby kolejne podejście już po uzupełnieniu pliku. Ta
            # sama odmowa stoi jeszcze raz w `bramka.wyslij` (w
            # `szyfruj_paczke`), żeby żadna inna droga do bramki nie omijała
            # sprawdzonych źródeł.
            jpk_szyfrowanie.certyfikat_mf(srodowisko)

            wiszaca = nierozstrzygnieta_proba(conn, okres, srodowisko)
            if wiszaca is not None:
                raise VatJpkError(
                    f"Deklaracja JPK_V7M za {okres} była już wysyłana "
                    f"({wiszaca['srodowisko']}, {wiszaca['rozpoczeto_ts']}), a wynik tej próby nie jest "
                    "rozstrzygnięty.\n"
                    "NIE WOLNO wysłać jej ponownie na ślepo: jeżeli tamta wysyłka doszła, "
                    "w urzędzie powstałaby druga deklaracja za ten sam okres.\n"
                    f"{_polecenia_dopytania(okres, srodowisko)}", kod="jpk.nierozstrzygnieta_wysylka"
                )

            # Bramka na TREŚĆ księgi (V-9): deklaracja złożona z księgi, do
            # której nie wszedł jeszcze dowód tego miesiąca, byłaby
            # nieprawdziwa wobec urzędu. Świadomie PRZED wierszem próby —
            # odmowa nie jest nierozstrzygniętą wysyłką, nic jeszcze nie
            # wyszło. `RozliczenieError` (kod `rozliczenie.wysylka_zablokowana`) propaguje się bez zmiany
            # typu, tak jak `VatJpkError` (kod `jpk.nierozstrzygnieta_wysylka`) wyżej.
            uslugi_rozliczenie.waliduj_gotowosc_wysylki(cfg, conn, okres)
            # Ponowna walidacja XSD PLIKU Z DYSKU: generator walidował XML
            # w chwili generowania (`jpk.v7m.generuj_v7m`), ale między
            # generowaniem a wysyłką plik mógł zostać zmieniony albo
            # uszkodzony. InitUpload otwiera sesję urzędu — odmowa PO nim
            # zostawiłaby sesję bez wyniku — więc to, co idzie do urzędu,
            # przechodzi schemę jeszcze raz, TU, przed wierszem próby.
            # Ten sam walidator co generator (`core.xsd`), nie druga
            # implementacja tej samej reguły.
            _wymagaj_brak_zaleglego_zapisu(conn, sciezka_xml, "JPK_V7M", okres)
            xml_bytes = sciezka_xml.read_bytes()
            _wymagaj_potwierdzonego_pliku(xml_bytes, oczekiwany_sha256, okres)
            walidacja = WalidatorXSD(
                cfg.sciezka("xsd") / "JPK_V7M(3)_schemat.xsd"
            ).waliduj(xml_bytes)
            if not walidacja.ok:
                raise VatJpkError(
                    f"Plik deklaracji {sciezka_xml} nie przechodzi schemy "
                    "JPK_V7M(3) w chwili wysyłki — od momentu generowania "
                    "został zmieniony albo uszkodzony. Wygeneruj deklarację "
                    "jeszcze raz; pliku JPK nie edytuje się ręcznie.\n"
                    f"Schemat: {walidacja.bledy[0]}",
                    kod="jpk.wysylka_plik_poza_schematem",
                )

            # Przyjęcie przed zgodnością z danymi: pierwotny plik po przyjęciu odmawia powodem `juz_przyjeta`,
            # a nie „plik nieaktualny”, bo zgodność liczy już złożenie korekty, którego pierwotny plik nie ma.
            skrot = _wymagaj_nieprzyjetej_wysylki(
                conn,
                okres=okres,
                srodowisko=srodowisko,
                tabela="proba_wysylki_jpk",
                sciezka_xml=sciezka_xml,
                xml_bytes=xml_bytes,
            )
            _wymagaj_zgodnosci_pliku_v7m(cfg, conn, okres, xml_bytes)
            _wymagaj_nowego_pliku(
                conn, okres, srodowisko, wysylka="jpk_v7m_wysylka", skrot=skrot, rodzaj="JPK_V7M"
            )
            # Odmowy bramki przed InitUpload (kwota przychodu z configu, dane autoryzujące,
            # szyfrowanie, nazwa pliku) są PRZED wierszem próby: nic nie wyszło, więc po
            # uzupełnieniu configu nie może zostać ślad blokujący kolejne podejście.
            jpk_bramka.sprawdz_przed_sesja(
                xml_bytes,
                cfg=cfg,
                srodowisko=srodowisko,
                tryb_autoryzacji=tryb_autoryzacji,
                sciezka_xml=sciezka_xml.with_name(nazwa_xml_wysylki(okres, srodowisko)),
            )
            # Dane wysłanego pliku idą do próby przed żądaniem: zamknięcie numerem i dopytanie czytają je stąd,
            # a nie z deklaracji, która mogła zostać wygenerowana ponownie.
            kursor_proby = conn.execute(
                "INSERT INTO proba_wysylki_jpk (okres, srodowisko, tryb_autoryzacji, "
                "skrot_pliku, p_51_do_zaplaty, sufiks_korekty, sciezka_xml_wysylki, p51_wysylki) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (okres, srodowisko, tryb_autoryzacji, skrot, p_51, _sufiks_korekty(sciezka_xml), str(sciezka_xml), p_51),
            )
            proba_id = wymagany_lastrowid(kursor_proby)

        try:
            wynik = jpk_bramka.wyslij(
                base_url,
                xml_bytes,
                cfg=cfg,
                srodowisko=srodowisko,
                tryb_autoryzacji=tryb_autoryzacji,
                client=client,
                # Bajty XML bierze bramka z `xml_bytes`; ścieżka niesie tylko nazwę w
                # `FileName` i paczce, więc testowa wysyłka ma znacznik `-TEST-` bez kopii pliku.
                sciezka_xml=sciezka_xml.with_name(nazwa_xml_wysylki(okres, srodowisko)),
                po_init_upload=lambda numer: _zapisz_numer_proby(conn, _TABELE_V7M, proba_id, numer),
            )
        except Exception as blad_wysylki:
            # Wyjątek z warstwy transportu (zerwane połączenie, timeout) nie
            # rozstrzyga, czy żądanie doszło do urzędu — po stronie klienta
            # wygląda tak samo niezależnie od tego, co zdążył zrobić serwer.
            # To samo dotyczy `TimeoutError` z wyczerpanego pollingu statusu:
            # numer referencyjny istnieje, wyniku brak. Próba zostaje
            # OTWARTA; zapisujemy wyłącznie treść błędu, do diagnozy.
            # `VatJpkError` z kodem `KOD_ODRZUCENIE` jest wprost przeciwny:
            # bramka ODPOWIEDZIAŁA jawną decyzją odmowną, więc próba zamyka
            # się jako odrzucona, a rejestr złożeń dostaje wiersz 'odrzucone'
            # z treścią odpowiedzi. Błąd InitUpload albo Put Blob przed FinishUpload
            # zamyka próbę bez wiersza, bo deklaracja nie doszła do domknięcia. Każdy
            # inny błąd bramki (FinishUpload, Status bez decyzji) zostaje otwarty: deklaracja
            # mogła dojść. Odmowy PRZED sesją (`jpk.szyfrowanie.*`,
            # `jpk.metadane.*`) nie dostają wiersza 'odrzucone'.
            _zamknij_probe_po_bledzie(
                conn,
                blad_wysylki,
                proba_id=proba_id,
                okres=okres,
                srodowisko=srodowisko,
                tryb_autoryzacji=tryb_autoryzacji,
                tabele=_TABELE_V7M,
            )
            if isinstance(blad_wysylki, (httpx.HTTPError, TimeoutError)):
                raise VatJpkError(_komunikat_wynik_nieznany(okres, srodowisko, blad_wysylki), kod=KOD_WYNIK_NIEZNANY) from blad_wysylki
            raise

        status, sciezka_upo = _zapisz_wynik_wysylki(
            conn,
            cfg,
            okres=okres,
            srodowisko=srodowisko,
            tryb_autoryzacji=tryb_autoryzacji,
            proba_id=proba_id,
            tabele=_TABELE_V7M,
            wynik=wynik,
            nazwa_upo_wysylki=nazwa_upo_wysylki,
            operacja_dziennika=_TABELE_V7M.operacja,
        )

        return WynikWysylkiIZapisu(
            okres=okres,
            srodowisko=srodowisko,
            wynik=wynik,
            status=status,
            sciezka_upo=sciezka_upo,
        )


def wyslij_v7k_i_zapisz(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    okres: str,
    *,
    kontekst: Kontekst,
    srodowisko: str,
    tryb_autoryzacji: TrybAutoryzacji = "dane_autoryzujace",
    client: httpx.Client | None = None,
    oczekiwany_sha256: str | None = None,
) -> WynikWysylkiIZapisu:
    """Wysyła do e-bramki JPK_VAT plik JPK_V7K już wygenerowany przez
    `jpk.v7k.generuj` dla `okres` i zapisuje wynik (`jpk_v7k_wysylka`, UPO
    na dysk gdy dostępne) — WYŁĄCZNIE po zewnętrznym, świadomym
    potwierdzeniu (operacja nieodwracalna, idzie do urzędu). Odrzucenie
    przez bramkę jest też zapisywane jako wiersz 'odrzucone' (audyt próby),
    po czym wyjątek propaguje się BEZ zmiany typu.

    Układ trzyczęściowy (wiersz próby ZANIM cokolwiek poleci do urzędu,
    wysyłka poza transakcją, zapis wyniku po bramce) i wszystkie odmowy
    przeniesione z `wyslij_v7m_i_zapisz` wyżej bez zmian, z pełnym
    uzasadnieniem. Różne są tylko tabele (migracja 0057:
    `jpk_v7k_deklaracja`, `proba_wysylki_jpk_v7k`, `jpk_v7k_wysylka`), nazwy
    operacji w dzienniku i nazwa pliku UPO.
    """
    with operacja(conn, kontekst):
        with transakcja(conn):
            # Brama metody podatnika ZANIM cokolwiek innego sprawdzimy:
            # odmowa nie zostawia wiersza próby (nic nie wyszło) i jest
            # pierwszym, co użytkownik musi poprawić.
            _wymagaj_metody_kwartalnej(conn, cfg, okres)
            _wymagaj_zastapienia_odrzuconych(conn, *podatki_postepowania.okres_kwartalu(okres))
            _wymagaj_numerow_ksef(conn, _sprzedaz_pliku_v7k(conn, cfg, okres, zwrot_zapisany_v7k(conn, okres)))
            conn.row_factory = sqlite3.Row
            wiersz = conn.execute(
                "SELECT sciezka_xml, p_51_do_zaplaty FROM jpk_v7k_deklaracja WHERE okres = ?", (okres,)
            ).fetchone()
            if wiersz is None:
                raise VatJpkError(
                    f"Brak wygenerowanego JPK_V7K za {okres} — wygeneruj go najpierw "
                    "(ekran „VAT i JPK”, przycisk „Generuj JPK_V7K”, albo `jpk v7k "
                    f"--okres {okres}` w CLI).", kod="jpk.brak_wygenerowanego"
                )
            sciezka_xml = Path(wiersz["sciezka_xml"])
            p_51 = wiersz["p_51_do_zaplaty"]

            # Odmowa środowiska i trybu autoryzacji PRZED wierszem próby, w tej
            # samej kolejności co w `wyslij_v7m_i_zapisz`: nic nie poszło, więc
            # nie zostaje ślad blokujący kolejne podejście.
            base_url = cfg.jpk_bramka_base_url(srodowisko)
            jpk_bramka.sprawdz_srodowisko(srodowisko)
            jpk_bramka.sprawdz_tryb_autoryzacji(cfg, tryb_autoryzacji)
            jpk_szyfrowanie.certyfikat_mf(srodowisko)

            nazwa_upo_wysylki = _straz_pliku_upo(
                conn, cfg, okres, srodowisko, sufiks=_sufiks_korekty(sciezka_xml), rodzaj="JPK_V7K"
            )

            wiszaca = nierozstrzygnieta_proba(
                conn, okres, srodowisko, tabela="proba_wysylki_jpk_v7k"
            )
            if wiszaca is not None:
                raise VatJpkError(
                    f"Deklaracja JPK_V7K za {okres} była już wysyłana "
                    f"({wiszaca['srodowisko']}, {wiszaca['rozpoczeto_ts']}), a wynik tej próby nie jest "
                    "rozstrzygnięty.\n"
                    "NIE WOLNO wysłać jej ponownie na ślepo: jeżeli tamta wysyłka doszła, "
                    "w urzędzie powstałaby druga deklaracja za ten sam okres.\n"
                    f"{_polecenia_dopytania(okres, srodowisko)}", kod="jpk.nierozstrzygnieta_wysylka"
                )

            # Bramka na TREŚĆ księgi (V-9) — miesiąc pliku, tak samo jak przy
            # V7M; odmowa nie jest nierozstrzygniętą wysyłką.
            uslugi_rozliczenie.waliduj_gotowosc_wysylki(cfg, conn, okres)

            # Ponowna walidacja XSD pliku z dysku, jak w V7M: od generowania do
            # wysyłki plik może się zmienić albo uszkodzić. Odmowa stoi PRZED
            # wierszem próby, bo sesja urzędu nie powstała.
            _wymagaj_brak_zaleglego_zapisu(conn, sciezka_xml, "JPK_V7K", okres)
            xml_bytes = sciezka_xml.read_bytes()
            _wymagaj_potwierdzonego_pliku(xml_bytes, oczekiwany_sha256, okres)
            walidacja = WalidatorXSD(
                cfg.sciezka("xsd") / "JPK_V7K(3)_schemat.xsd"
            ).waliduj(xml_bytes)
            if not walidacja.ok:
                raise VatJpkError(
                    f"Plik deklaracji {sciezka_xml} nie przechodzi schemy "
                    "JPK_V7K(3) w chwili wysyłki — od momentu generowania został "
                    "zmieniony albo uszkodzony. Wygeneruj JPK_V7K jeszcze raz; pliku "
                    "JPK nie edytuje się ręcznie.\n"
                    f"Schemat: {walidacja.bledy[0]}",
                    kod="jpk.wysylka_plik_poza_schematem",
                )

            # Przyjęcie przed zgodnością z danymi, tak jak w `wyslij_v7m_i_zapisz`.
            skrot = _wymagaj_nieprzyjetej_wysylki(
                conn,
                okres=okres,
                srodowisko=srodowisko,
                tabela="proba_wysylki_jpk_v7k",
                sciezka_xml=sciezka_xml,
                xml_bytes=xml_bytes,
            )
            _wymagaj_zgodnosci_pliku_v7k(cfg, conn, okres, xml_bytes)
            _wymagaj_nowego_pliku(
                conn, okres, srodowisko, wysylka="jpk_v7k_wysylka", skrot=skrot, rodzaj="JPK_V7K"
            )
            # Te same odmowy bramki co w V7M, też PRZED wierszem próby.
            jpk_bramka.sprawdz_przed_sesja(
                xml_bytes,
                cfg=cfg,
                srodowisko=srodowisko,
                tryb_autoryzacji=tryb_autoryzacji,
                sciezka_xml=sciezka_xml.with_name(nazwa_xml_wysylki(okres, srodowisko, rodzaj="JPK_V7K")),
            )
            # Skrót, P_51 i sufiks pliku idą do próby przed żądaniem: zamknięcie numerem i dopytanie czytają je stąd.
            kursor_proby = conn.execute(
                "INSERT INTO proba_wysylki_jpk_v7k (okres, srodowisko, tryb_autoryzacji, "
                "skrot_pliku, p_51_do_zaplaty, sufiks_korekty, sciezka_xml_wysylki, p51_wysylki) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (okres, srodowisko, tryb_autoryzacji, skrot, p_51, _sufiks_korekty(sciezka_xml), str(sciezka_xml), p_51),
            )
            proba_id = wymagany_lastrowid(kursor_proby)

        try:
            wynik = jpk_bramka.wyslij(
                base_url,
                xml_bytes,
                cfg=cfg,
                srodowisko=srodowisko,
                tryb_autoryzacji=tryb_autoryzacji,
                client=client,
                sciezka_xml=sciezka_xml.with_name(nazwa_xml_wysylki(okres, srodowisko, rodzaj="JPK_V7K")),
                po_init_upload=lambda numer: _zapisz_numer_proby(conn, _TABELE_V7K, proba_id, numer),
            )
        except Exception as blad_wysylki:
            # Wyjątek z warstwy HTTP nie rozstrzyga, czy żądanie doszło do
            # urzędu: próba zostaje OTWARTA, chyba że bramka odpowiedziała jawnie.
            # Podział kodów jak w V7M, w jednym miejscu (`_zamknij_probe_po_bledzie`).
            _zamknij_probe_po_bledzie(
                conn,
                blad_wysylki,
                proba_id=proba_id,
                okres=okres,
                srodowisko=srodowisko,
                tryb_autoryzacji=tryb_autoryzacji,
                tabele=_TABELE_V7K,
            )
            if isinstance(blad_wysylki, (httpx.HTTPError, TimeoutError)):
                raise VatJpkError(_komunikat_wynik_nieznany(okres, srodowisko, blad_wysylki), kod=KOD_WYNIK_NIEZNANY) from blad_wysylki
            raise

        status, sciezka_upo = _zapisz_wynik_wysylki(
            conn,
            cfg,
            okres=okres,
            srodowisko=srodowisko,
            tryb_autoryzacji=tryb_autoryzacji,
            proba_id=proba_id,
            tabele=_TABELE_V7K,
            wynik=wynik,
            nazwa_upo_wysylki=nazwa_upo_wysylki,
            operacja_dziennika=_TABELE_V7K.operacja,
        )
        return WynikWysylkiIZapisu(
            okres=okres,
            srodowisko=srodowisko,
            wynik=wynik,
            status=status,
            sciezka_upo=sciezka_upo,
        )


def _zapisz_wynik_wysylki(
    conn: sqlite3.Connection,
    cfg: Konfiguracja,
    *,
    okres: str,
    srodowisko: str,
    tryb_autoryzacji: TrybAutoryzacji,
    proba_id: int,
    tabele: _TabeleWysylki,
    wynik: WynikWysylkiJPK,
    nazwa_upo_wysylki: str,
    operacja_dziennika: str,
) -> tuple[str, Path | None]:
    """Wspólny ogon wysyłki i dopytania: wiersz rejestru złożeń, zamknięcie próby i UPO na dysk.
    Wysyłka leży poza transakcją, więc ten zapis idzie dopiero po odpowiedzi bramki. Plik UPO
    trafia na dysk po commicie (`zapisz_wpis_z_plikiem`). Zwraca status wiersza i ścieżkę UPO."""
    sciezka_upo: Path | None = None
    upo_xml = wynik.upo_xml
    if upo_xml is not None:
        katalog = cfg.sciezka("biezace") / str(int(okres[:4])) / "jpk"
        sciezka_upo = katalog / nazwa_upo_wysylki

    status = "przetworzone" if wynik.przetworzone else "wyslane"
    with transakcja(conn):
        # Przyjęcie bramki wygrywa z zamknięciem ręcznym. Próba otwarta albo zamknięta ręcznie bez numeru
        # (`odrzucone`) dostaje wynik bramki. Próba zamknięta ręcznie z numerem (`wyslane`) zostaje jak jest,
        # a jej wiersz rejestru niżej dostaje UPO. Drugie przyjęcie tej samej próby też nie zmienia jej wyniku.
        conn.execute(
            f"""
            UPDATE {tabele.proba} SET
                zakonczono_ts = strftime('%Y-%m-%dT%H:%M:%fZ', 'now'),
                wynik = ?, numer_referencyjny = ?
            WHERE id = ? AND (zakonczono_ts IS NULL OR wynik = 'odrzucone')
            """,
            (status, wynik.numer_referencyjny, proba_id),
        )
        # Na przyjętą próbę jest dokładnie jeden wiersz rejestru. Zamknięcie ręczne z numerem już go założyło,
        # więc wtedy wiersz się uzupełnia. Wiąże je z próbą moment wysyłki: `wyslano_ts` wiersza to `rozpoczeto_ts`
        # próby. Transakcja otwiera `BEGIN IMMEDIATE`, więc odczyt i zapis nie wyścigują się z innym procesem.
        wiersz = conn.execute(
            f"SELECT id, status FROM {tabele.wysylka} WHERE okres = ? AND srodowisko = ? "
            f"AND wyslano_ts = (SELECT rozpoczeto_ts FROM {tabele.proba} WHERE id = ?) "
            "ORDER BY id DESC LIMIT 1",
            (okres, srodowisko, proba_id),
        ).fetchone()
        if wiersz is None:
            # P_51, skrót i moment wysyłki bierzą się z próby, czyli z pliku, który poszedł do urzędu.
            conn.execute(
                f"INSERT INTO {tabele.wysylka} (okres, tryb_autoryzacji, srodowisko, status, numer_referencyjny, "
                f"upo_ref, sciezka_upo, skrot_pliku, p_51_do_zaplaty, wyslano_ts) "
                f"SELECT ?, ?, ?, ?, ?, ?, ?, skrot_pliku, p_51_do_zaplaty, rozpoczeto_ts "
                f"FROM {tabele.proba} WHERE id = ?",
                (
                    okres,
                    tryb_autoryzacji,
                    srodowisko,
                    status,
                    wynik.numer_referencyjny,
                    wynik.upo_ref,
                    str(sciezka_upo) if sciezka_upo else None,
                    proba_id,
                ),
            )
        else:
            # Wiersz z ręcznego zamknięcia ma `przetworzone` albo `wyslane`. Przyjęcie go nie cofa: dopisuje numer,
            # UPO i ewentualnie przetworzenie.
            status = "przetworzone" if "przetworzone" in (status, wiersz[1]) else "wyslane"
            conn.execute(
                f"UPDATE {tabele.wysylka} SET status = ?, numer_referencyjny = ?, "
                "upo_ref = COALESCE(?, upo_ref), sciezka_upo = COALESCE(?, sciezka_upo) WHERE id = ?",
                (
                    status,
                    wynik.numer_referencyjny,
                    wynik.upo_ref,
                    str(sciezka_upo) if sciezka_upo else None,
                    wiersz[0],
                ),
            )
        dane_po = {
            "okres": okres,
            "status": status,
            "numer_referencyjny": wynik.numer_referencyjny,
        }
        if upo_xml is not None and sciezka_upo is not None:
            zapisz_wpis_z_plikiem(
                conn,
                operacja=operacja_dziennika,
                encja=tabele.wysylka,
                sciezka=sciezka_upo,
                bajty=upo_xml,
                dane_po=dane_po,
            )
        else:
            dziennik.zapisz(
                conn,
                operacja=operacja_dziennika,
                encja=tabele.wysylka,
                dane_po=dane_po,
            )
    return status, sciezka_upo


def _otwarta_proba(
    conn: sqlite3.Connection, okres: str, srodowisko: str, *, rodzaj: str | None = None
) -> tuple[_TabeleWysylki, sqlite3.Row]:
    """Nierozstrzygnięta próba za `okres` na bramkę `srodowisko`, z tabelą V7M albo V7K. `rodzaj` zawęaza
    wybór do jednego rodzaju. Program nie zgaduje: brak próby albo dwie naraz (bez `rodzaju`) to odmowa z komunikatem."""
    if rodzaj is not None and rodzaj not in (_TABELE_V7M.rodzaj, _TABELE_V7K.rodzaj):
        raise VatJpkError(
            f"Nieznany rodzaj {rodzaj!r}: podaj JPK_V7M albo JPK_V7K.", kod="jpk.rodzaj_nieznany"
        )
    znalezione: list[tuple[_TabeleWysylki, sqlite3.Row]] = []
    for tabele in (_TABELE_V7M, _TABELE_V7K):
        if rodzaj is not None and tabele.rodzaj != rodzaj:
            continue
        wiersz = nierozstrzygnieta_proba(conn, okres, srodowisko, tabela=tabele.proba)
        if wiersz is not None:
            znalezione.append((tabele, wiersz))
    if not znalezione:
        raise VatJpkError(
            f"Nie ma nierozstrzygniętej próby wysyłki {rodzaj or 'JPK'} za {okres} na bramkę {srodowisko}.",
            kod="jpk.brak_nierozstrzygnietej_proby",
        )
    if len(znalezione) > 1:
        raise VatJpkError(
            f"Za {okres} na bramkę {srodowisko} są nierozstrzygnięte próby JPK_V7M i JPK_V7K naraz. "
            "Program nie wie, którą wybrać. Sprawdź w e-Urzędzie Skarbowym, która deklaracja jest "
            "zarejestrowana, i zamknij tę, której nie ma, poleceniem `jpk zamknij-probe --rodzaj JPK_V7M` "
            "albo `--rodzaj JPK_V7K`.",
            kod="jpk.dwie_nierozstrzygniete_proby",
        )
    return znalezione[0]


def dopytaj_status_wysylki(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    okres: str,
    *,
    kontekst: Kontekst,
    srodowisko: str,
    client: httpx.Client | None = None,
) -> WynikWysylkiIZapisu:
    """Serwis: dopytuje bramkę o wynik nierozstrzygniętej wysyłki JPK_V7M albo JPK_V7K za `okres`
    po numerze referencyjnym z wiersza próby. Niczego nie składa ponownie: sesja w bramce już istnieje.

    Przyjęcie zapisuje się tą samą ścieżką co wysyłka: rejestr złożeń, zamknięta próba i UPO na dysku.
    Odmowa zamyka próbę jako odrzuconą. Duplikat, status w toku, 300 i błąd transportu zostawiają próbę
    otwartą, a treść błędu idzie do `szczegoly`. Próba bez numeru referencyjnego to odmowa bez pytania bramki.
    Nazwa UPO i P_51 biorą się z danych wysłanego pliku zapisanych w próbie, a nie z bieżącej deklaracji;
    kolizja nazwy UPO odmawia przed zapytaniem bramki. Cała operacja idzie w jednym `operacja`, więc
    dziennik niesie `command_id` i `source` przy każdym zapisie."""
    jpk_bramka.sprawdz_srodowisko(srodowisko)
    with operacja(conn, kontekst):
        with transakcja(conn):
            tabele, wiersz = _otwarta_proba(conn, okres, srodowisko)
            numer = wiersz["numer_referencyjny"]
            if numer is None:
                raise VatJpkError(
                    f"Próba wysyłki {tabele.rodzaj} za {okres} nie ma numeru referencyjnego: wysyłka "
                    "przerwała się przed otwarciem sesji w bramce, więc nie ma czego dopytać. Sprawdź "
                    "w e-Urzędzie Skarbowym, czy deklaracja jest zarejestrowana, i zamknij próbę "
                    "poleceniem `jpk zamknij-probe`.",
                    kod="jpk.dopytanie_bez_numeru",
                )
            proba_id = int(wiersz["id"])
            tryb_autoryzacji = wiersz["tryb_autoryzacji"]
            base_url = cfg.jpk_bramka_base_url(srodowisko)
            # Nazwa UPO idzie z pliku wysłanego, czyli z próby, a nie z bieżącej deklaracji: po
            # ponownym generowaniu deklaracja na dysku może mieć inny sufiks niż ten, który trafił do urzędu.
            if wiersz["sufiks_korekty"] is None:
                raise VatJpkError(
                    f"Próba wysyłki {tabele.rodzaj} za {okres} została zapisana przed zapisem danych pliku "
                    "(nazwa UPO, kwota). Program nie zgaduje tych danych. Sprawdź w e-Urzędzie Skarbowym, czy "
                    "deklaracja jest zarejestrowana, i zamknij próbę poleceniem `jpk zamknij-probe`.",
                    kod="jpk.proba_bez_danych_pliku",
                )
            nazwa_upo_wysylki = _straz_pliku_upo(
                conn, cfg, okres, srodowisko, sufiks=wiersz["sufiks_korekty"], rodzaj=tabele.rodzaj
            )

        # Pytanie do bramki poza transakcją, jak wysyłka. Wynik zapisuje się dopiero po odpowiedzi.
        try:
            wynik = jpk_bramka.sprawdz_status(base_url, str(numer), client=client)
        except Exception as blad:
            _zamknij_probe_po_bledzie(
                conn,
                blad,
                proba_id=proba_id,
                okres=okres,
                srodowisko=srodowisko,
                tryb_autoryzacji=tryb_autoryzacji,
                tabele=tabele,
            )
            raise

        status, sciezka_upo = _zapisz_wynik_wysylki(
            conn,
            cfg,
            okres=okres,
            srodowisko=srodowisko,
            tryb_autoryzacji=tryb_autoryzacji,
            proba_id=proba_id,
            tabele=tabele,
            wynik=wynik,
            nazwa_upo_wysylki=nazwa_upo_wysylki,
            operacja_dziennika=f"{tabele.operacja}.dopytanie",
        )
    return WynikWysylkiIZapisu(
        okres=okres,
        srodowisko=srodowisko,
        wynik=wynik,
        status=status,
        sciezka_upo=sciezka_upo,
    )


@dataclass(frozen=True)
class PodgladV7:
    """Kwoty JPK_V7M albo JPK_V7K pokazane przed zapisem. Podgląd nic nie zapisuje.

    `sha256` to skrót bajtów pliku, który zapis z tą samą `data_wytworzenia` wyprodukuje. Zapis z
    podglądu (`generuj_v7m(oczekiwany_sha256=...)`) odmawia, gdy dane zmieniły się od podglądu.
    Kwoty P_38-P_53 są None dla pliku za pierwszy albo drugi miesiąc kwartału V7K, bo ten plik nie niesie deklaracji.
    """

    okres: str
    rodzaj: Literal["JPK_V7M", "JPK_V7K"]
    data_wytworzenia: str
    sha256: str
    cel_zlozenia: int
    p_38: Decimal | None
    p_48: Decimal | None
    p_51: Decimal | None
    p_53: Decimal | None
    zwrot_termin: str | None
    uzasadnienie: str | None
    uwagi: tuple[str, ...]


def _tekst_uzasadnienia(uzasadnienie: str | None) -> str | None:
    """Uzasadnienie przycięte jak w `podatki.korekta.sprawdz`. Podgląd, zapis i kontrola zgodności budują bajty
    z tego samego tekstu, więc skrót z podglądu pasuje do pliku."""
    if not uzasadnienie:
        return None
    return uzasadnienie.strip() or None


def zapis_z_podgladu(
    data_wytworzenia: str | None, oczekiwany_sha256: str | None
) -> tuple[datetime | None, str | None]:
    """Data wytworzenia i skrót z podglądu, tak jak przychodzą z formularza albo z wiersza poleceń. Adaptery i CLI
    biorą oba pola stąd. Odmawia, gdy jedno jest bez drugiego albo gdy data nie jest czytelna: program nie zgaduje daty."""
    if data_wytworzenia is None and oczekiwany_sha256 is None:
        return None, None
    if oczekiwany_sha256 is None:
        raise VatJpkError(
            "Datę wytworzenia podaje się tylko razem z SHA-256 z podglądu. Pokaż podgląd i zapisz z niego.",
            kod="jpk.data_bez_podgladu",
        )
    if data_wytworzenia is None:
        raise VatJpkError(
            "Zapis z podglądu wymaga daty wytworzenia z tego podglądu.", kod="jpk.podglad_bez_daty"
        )
    try:
        wytworzenie = datetime.fromisoformat(data_wytworzenia.strip())
    except ValueError as blad:
        raise VatJpkError(
            "Data wytworzenia nie jest z podglądu albo jest zepsuta. Przepisz ją z podglądu bez zmian.",
            kod="jpk.data_wytworzenia_zla",
        ) from blad
    return wytworzenie, oczekiwany_sha256.strip().lower()


def _wymagaj_korekty_na_dzis(
    conn: sqlite3.Connection,
    *,
    deklaracja: str,
    okres_od: str,
    okres_do: str,
    cel_zlozenia: int,
    nadplata: Decimal | None,
    uzasadnienie: str | None,
) -> None:
    """Zapis z podglądu sprawdza korektę także na dzisiejszy dzień. Data wytworzenia z podglądu może być wsteczna,
    a od dnia wytworzenia zależałyby zawieszenie korekty i uzasadnienie z art. 81 § 2b OP, więc wsteczna data
    nie może ich obejść."""
    dzis = zegar.teraz().date()
    podatki_postepowania.sprawdz_korekty(
        conn,
        deklaracja=deklaracja,
        okres_od=okres_od,
        okres_do=okres_do,
        cel_zlozenia=cel_zlozenia,
        na_dzien=dzis,
    )
    podatki_korekta.sprawdz(cel_zlozenia=cel_zlozenia, nadplata=nadplata, uzasadnienie=uzasadnienie, na_dzien=dzis)


def _nadplata_v7m(conn: sqlite3.Connection, okres: str, dane: jpk_dane.DaneOkresuJPK) -> Decimal | None:
    return jpk_dane.nadplata_korekty(conn, okres, dane.p_51_do_zaplaty) if dane.cel_zlozenia == 2 else Decimal(0)


def _nadplata_v7k(conn: sqlite3.Connection, okres: str, dane: jpk_dane.DaneKwartaluV7K) -> Decimal | None:
    """Nadpłatę niesie deklaracja kwartalna. Plik za miesiąc 1 albo 2 kwartału jej nie ma, więc progu nie liczymy."""
    if dane.z_deklaracja and dane.cel_zlozenia == 2:
        return jpk_dane.nadplata_korekty(conn, okres, dane.kwartal_dane.p_51_do_zaplaty, kwartalny=True)
    return Decimal(0)


def _zbuduj_v7m(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    okres: str,
    *,
    wytworzenie: datetime,
    zwrot_termin: str | None,
    uzasadnienie: str | None,
) -> tuple[jpk_dane.DaneOkresuJPK, str | None, bytes]:
    """Dane, uzasadnienie i bajty JPK_V7M z JEDNEGO odczytu `jpk.dane.zbierz`. Kwoty pokazane w podglądzie i bajty
    pliku idą z tego samego obiektu danych. Bramy, kontrole i budowniczy jak w `jpk.v7m.generuj`."""
    _wymagaj_metody_miesiecznej(conn, cfg, okres)
    _wymagaj_zastapienia_odrzuconych(conn, okres, okres)
    _wymagaj_numerow_ksef(conn, _sprzedaz_pliku_v7m(conn, cfg, okres, zwrot_termin))
    _wymagaj_przeliczonych_wierszy_oss(conn, okres, (okres,))
    korekty = uslugi_zwolnienie_vat.korekty_zakupu(cfg, conn, okres)
    dane = jpk_dane.zbierz(conn, okres, cfg=cfg, korekty=korekty, zwrot_termin=zwrot_termin)
    _wymagaj_stawek_krajowych(dane.odmowy_pozycji, okres, skutek="Nic nie zapisano")
    dane.wymagaj_p_39()
    podatki_postepowania.sprawdz_korekty(
        conn,
        deklaracja="JPK_V7M",
        okres_od=okres,
        okres_do=okres,
        cel_zlozenia=dane.cel_zlozenia,
        na_dzien=wytworzenie.date(),
    )
    tekst = podatki_korekta.sprawdz(
        cel_zlozenia=dane.cel_zlozenia,
        nadplata=_nadplata_v7m(conn, okres, dane),
        uzasadnienie=uzasadnienie,
        na_dzien=wytworzenie.date(),
    )
    bajty = jpk_v7m.budowniczy_xml(cfg)(
        dane,
        kod_urzedu=jpk_v7m.kod_urzedu_okresu(cfg, conn, okres, wytworzenie.date()),
        data_wytworzenia=wytworzenie,
        uzasadnienie=tekst,
    )
    WalidatorXSD(cfg.sciezka("xsd") / "JPK_V7M(3)_schemat.xsd").waliduj_lub_wyjatek(bajty)
    return dane, tekst, bajty


def _zbuduj_v7k(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    okres: str,
    *,
    wytworzenie: datetime,
    zwrot_termin: str | None,
    uzasadnienie: str | None,
) -> tuple[jpk_dane.DaneKwartaluV7K, str | None, bytes, dict[str, jpk_dane.KorektyZakupu]]:
    """Dane, uzasadnienie, bajty i korekty JPK_V7K z JEDNEGO odczytu `jpk.dane.zbierz_kwartal`, jak `_zbuduj_v7m`.
    Korekty idą z wynikiem, bo ostrzeżenie o zmianie po deklaracji czyta je obok danych.
    Bramy i kontrole jak w `jpk.v7k.generuj`."""
    _wymagaj_metody_kwartalnej(conn, cfg, okres)
    _wymagaj_zastapienia_odrzuconych(conn, *podatki_postepowania.okres_kwartalu(okres))
    _wymagaj_numerow_ksef(conn, _sprzedaz_pliku_v7k(conn, cfg, okres, zwrot_termin))
    _wymagaj_przeliczonych_wierszy_oss(conn, okres, _miesiace_pliku_v7k(okres))
    korekty = uslugi_zwolnienie_vat.korekty_kwartalu(cfg, conn, okres)
    dane = jpk_dane.zbierz_kwartal(conn, okres, cfg=cfg, korekty=korekty, zwrot_termin=zwrot_termin)
    _wymagaj_stawek_krajowych(dane.odmowy_pliku, okres, skutek="Nic nie zapisano")
    podatki_maly.wymagaj_maly_podatnik_vat(conn, rok=int(okres[:4]), od_dzialalnosci=cfg.data_rozpoczecia)
    jpk_v7k._wymagaj_miesiecznego_nie_kwartalnego(conn, okres)
    jpk_v7k._wymagaj_sprzedazy_roku_w_limicie(conn, okres)
    if dane.z_deklaracja:
        dane.kwartal_dane.wymagaj_p_39()
    if zwrot_termin is not None and not dane.z_deklaracja:
        raise VatJpkError(
            f"Zwrot nadwyżki dotyczy deklaracji kwartalnej, a ta jest tylko w pliku za ostatni "
            f"miesiąc kwartału. Wybierz zwrot dla okresu {okres}, który jest ostatnim miesiącem kwartału, "
            "albo zostaw bez zwrotu.",
            kod="jpk.zwrot_bez_deklaracji",
        )
    kw_od, kw_do = podatki_postepowania.okres_kwartalu(okres)
    podatki_postepowania.sprawdz_korekty(
        conn,
        deklaracja="JPK_V7K",
        okres_od=kw_od,
        okres_do=kw_do,
        cel_zlozenia=dane.cel_zlozenia,
        na_dzien=wytworzenie.date(),
    )
    tekst = podatki_korekta.sprawdz(
        cel_zlozenia=dane.cel_zlozenia,
        nadplata=_nadplata_v7k(conn, okres, dane),
        uzasadnienie=uzasadnienie,
        na_dzien=wytworzenie.date(),
    )
    if tekst is not None and not dane.z_deklaracja:
        raise PodatkiError(
            "Uzasadnienie korekty idzie do deklaracji kwartalnej, a plik za ten miesiąc jej "
            "nie ma. Złóż korektę za ostatni miesiąc kwartału albo usuń --uzasadnienie.",
            kod="jpk.v7k_uzasadnienie_bez_deklaracji",
        )
    bajty = jpk_v7k.budowniczy_xml(cfg)(
        dane,
        kod_urzedu=jpk_v7m.kod_urzedu_okresu(cfg, conn, okres, wytworzenie.date()),
        data_wytworzenia=wytworzenie,
        uzasadnienie=tekst,
    )
    WalidatorXSD(cfg.sciezka("xsd") / "JPK_V7K(3)_schemat.xsd").waliduj_lub_wyjatek(bajty)
    return dane, tekst, bajty, korekty


def _uwagi_podgladu(
    uwagi: tuple[str, ...], p_53: Decimal | None, zwrot_termin: str | None
) -> tuple[str, ...]:
    """Uwagi podglądu z dopiskiem o nadwyżce. Nadwyżka bez wybranego zwrotu idzie na następny okres, więc
    podgląd to mówi wprost i pokazuje, jak wybrać zwrot."""
    if p_53 is None or p_53 <= 0 or zwrot_termin is not None:
        return uwagi
    return (
        *uwagi,
        f"Nadwyżka {formatuj_kwote(p_53)} zł przejdzie na następny okres. "
        "Jeśli chcesz zwrotu, wybierz termin zwrotu i przygotuj podgląd ponownie.",
    )


def przygotuj_v7m(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    okres: str,
    *,
    data_wytworzenia: datetime | None = None,
    zwrot_termin: str | None = None,
    uzasadnienie: str | None = None,
) -> PodgladV7:
    """Podgląd JPK_V7M za `okres` przed zapisem. Nic nie zapisuje: bez `operacja` i `transakcja`. Bajty składa
    `_zbuduj_v7m`, tak samo jak zapis, więc skrót pasuje do pliku, który zapis z tą samą `data_wytworzenia` wyprodukuje.
    XSD sprawdza się już tutaj: program nie pokazuje kwot z pliku, którego nie wypuści."""
    uzasadnienie = _tekst_uzasadnienia(uzasadnienie)
    wytworzenie = data_wytworzenia or zegar.teraz()
    dane, tekst, bajty = _zbuduj_v7m(
        cfg, conn, okres, wytworzenie=wytworzenie, zwrot_termin=zwrot_termin, uzasadnienie=uzasadnienie
    )
    return PodgladV7(
        okres=okres,
        rodzaj="JPK_V7M",
        data_wytworzenia=wytworzenie.isoformat(),
        sha256=_skrot_pliku(bajty),
        cel_zlozenia=dane.cel_zlozenia,
        p_38=dane.p_38_podatek_nalezny,
        p_48=dane.p_48_podatek_naliczony,
        p_51=dane.p_51_do_zaplaty,
        p_53=dane.p_53_nadwyzka_naliczonego,
        zwrot_termin=zwrot_termin,
        uzasadnienie=tekst,
        uwagi=_uwagi_podgladu(dane.uwagi_pozycji, dane.p_53_nadwyzka_naliczonego, zwrot_termin),
    )


def przygotuj_v7k(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    okres: str,
    *,
    data_wytworzenia: datetime | None = None,
    zwrot_termin: str | None = None,
    uzasadnienie: str | None = None,
) -> PodgladV7:
    """Podgląd JPK_V7K za kwartał z `okres` przed zapisem, jak `przygotuj_v7m`. Kwoty kwartału niesie tylko plik za
    ostatni miesiąc (z deklaracją), więc za pierwszy i drugi miesiąc zostają None."""
    uzasadnienie = _tekst_uzasadnienia(uzasadnienie)
    wytworzenie = data_wytworzenia or zegar.teraz()
    dane, tekst, bajty, korekty = _zbuduj_v7k(
        cfg, conn, okres, wytworzenie=wytworzenie, zwrot_termin=zwrot_termin, uzasadnienie=uzasadnienie
    )
    # Te same ostrzeżenia co `generuj_v7k`, żeby podgląd nie pokazał mniej niż zapis.
    ostrzezenia = tuple(
        uwaga
        for uwaga in (
            jpk_v7k.ostrzezenie_kwartalne(cfg, conn, okres, cfg.data_rozpoczecia),
            jpk_v7k.ostrzezenie_zmiany_po_deklaracji(conn, okres, dane, korekty, cfg),
            jpk_v7k.ostrzezenie_kasowe_bez_zaplaty(conn, okres),
        )
        if uwaga
    )
    kwoty = dane.kwartal_dane if dane.z_deklaracja else None
    return PodgladV7(
        okres=okres,
        rodzaj="JPK_V7K",
        data_wytworzenia=wytworzenie.isoformat(),
        sha256=_skrot_pliku(bajty),
        cel_zlozenia=dane.cel_zlozenia,
        p_38=kwoty.p_38_podatek_nalezny if kwoty else None,
        p_48=kwoty.p_48_podatek_naliczony if kwoty else None,
        p_51=kwoty.p_51_do_zaplaty if kwoty else None,
        p_53=kwoty.p_53_nadwyzka_naliczonego if kwoty else None,
        zwrot_termin=zwrot_termin,
        uzasadnienie=tekst,
        uwagi=_uwagi_podgladu(
            (*(kwoty or dane.miesiac).uwagi_pozycji, *ostrzezenia),
            kwoty.p_53_nadwyzka_naliczonego if kwoty else None,
            zwrot_termin,
        ),
    )


def generuj_v7m(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    okres: str,
    *,
    kontekst: Kontekst,
    data_wytworzenia: datetime | None = None,
    zwrot_termin: str | None = None,
    uzasadnienie: str | None = None,
    oczekiwany_sha256: str | None = None,
) -> jpk_v7m.WynikGeneracji:
    """Brama do generowania JPK_V7M.

    Sama generacja mieszka w `jpk.v7m.generuj` i to się nie zmienia —
    ta funkcja istnieje po to, żeby okno i wiersz poleceń miały JEDNO
    wejście do operacji, która MUTUJE bazę (UPSERT do
    `jpk_v7m_deklaracja`). Do obie strony wołały moduł domenowy
    wprost i była to jedyna droga do bazy omijająca `uslugi/` — reguła 1
    testu architektury pilnuje teraz, żeby nie wróciła.

    `oczekiwany_sha256` to skrót pliku z `przygotuj_v7m` (podgląd). Bajty składa się
    ponownie z tą samą `data_wytworzenia` i przy różnicy nic nie idzie na dysk ani do bazy.
    """
    uzasadnienie = _tekst_uzasadnienia(uzasadnienie)
    if oczekiwany_sha256 is not None and data_wytworzenia is None:
        raise VatJpkError(
            "Zapis z podglądu wymaga daty wytworzenia z tego podglądu.", kod="jpk.podglad_bez_daty"
        )
    with operacja(conn, kontekst), transakcja(conn):
        _wymagaj_metody_miesiecznej(conn, cfg, okres)
        _wymagaj_zastapienia_odrzuconych(conn, okres, okres)
        _wymagaj_numerow_ksef(conn, _sprzedaz_pliku_v7m(conn, cfg, okres, zwrot_termin))
        _wymagaj_przeliczonych_wierszy_oss(conn, okres, (okres,))
        korekty = uslugi_zwolnienie_vat.korekty_zakupu(cfg, conn, okres)
        # Przed generacją, bo ona zapisuje plik i wiersz deklaracji.
        _wymagaj_stawek_krajowych(
            jpk_dane.zbierz(conn, okres, cfg=cfg, korekty=korekty).odmowy_pozycji, okres, skutek="Nic nie zapisano"
        )
        if oczekiwany_sha256 is not None and data_wytworzenia is not None:
            dane, _, bajty = _zbuduj_v7m(
                cfg, conn, okres, wytworzenie=data_wytworzenia, zwrot_termin=zwrot_termin, uzasadnienie=uzasadnienie
            )
            # Data z podglądu może być wsteczna, więc korektę sprawdzam także na dziś.
            _wymagaj_korekty_na_dzis(
                conn,
                deklaracja="JPK_V7M",
                okres_od=okres,
                okres_do=okres,
                cel_zlozenia=dane.cel_zlozenia,
                nadplata=_nadplata_v7m(conn, okres, dane),
                uzasadnienie=uzasadnienie,
            )
            _wymagaj_potwierdzonego_pliku(bajty, oczekiwany_sha256, okres, z_podgladu=True)
        return jpk_v7m.generuj(
            conn,
            cfg,
            okres,
            korekty=korekty,
            data_wytworzenia=data_wytworzenia,
            zwrot_termin=zwrot_termin,
            uzasadnienie=uzasadnienie,
        )


def generuj_v7k(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    okres: str,
    *,
    kontekst: Kontekst,
    data_wytworzenia: datetime | None = None,
    zwrot_termin: str | None = None,
    uzasadnienie: str | None = None,
    oczekiwany_sha256: str | None = None,
) -> jpk_v7k.WynikGeneracjiV7K:
    """Brama do generowania JPK_V7K — odpowiednik `generuj_v7m` wyżej, ten
    sam powód istnienia: okno, strona i wiersz poleceń mają JEDNO wejście do
    operacji, która MUTUJE bazę (UPSERT do `jpk_v7k_deklaracja`). Generacja
    mieszka w `jpk.v7k.generuj` i to się nie zmienia.

    Brama `_wymagaj_metody_kwartalnej` stoi PRZED generacją (art. 99
    ust. 3 ustawy o VAT): plik V7K nie powstaje w ogóle, gdy profil
    podatnika mówi „miesięczna”, ani gdy metody z profilu wybrać się nie
    da — generator nie miałby czego składać."""
    if oczekiwany_sha256 is not None and data_wytworzenia is None:
        raise VatJpkError(
            "Zapis z podglądu wymaga daty wytworzenia z tego podglądu.", kod="jpk.podglad_bez_daty"
        )
    uzasadnienie = _tekst_uzasadnienia(uzasadnienie)
    with operacja(conn, kontekst), transakcja(conn):
        _wymagaj_metody_kwartalnej(conn, cfg, okres)
        _wymagaj_zastapienia_odrzuconych(conn, *podatki_postepowania.okres_kwartalu(okres))
        _wymagaj_numerow_ksef(conn, _sprzedaz_pliku_v7k(conn, cfg, okres, zwrot_termin))
        _wymagaj_przeliczonych_wierszy_oss(conn, okres, _miesiace_pliku_v7k(okres))
        korekty = uslugi_zwolnienie_vat.korekty_kwartalu(cfg, conn, okres)
        # Przed generacją, bo ona zapisuje plik i wiersz deklaracji.
        _wymagaj_stawek_krajowych(
            jpk_dane.zbierz_kwartal(conn, okres, cfg=cfg, korekty=korekty).odmowy_pliku,
            okres,
            skutek="Nic nie zapisano",
        )
        if oczekiwany_sha256 is not None and data_wytworzenia is not None:
            dane, _, bajty, _ = _zbuduj_v7k(
                cfg, conn, okres, wytworzenie=data_wytworzenia, zwrot_termin=zwrot_termin, uzasadnienie=uzasadnienie
            )
            kw_od, kw_do = podatki_postepowania.okres_kwartalu(okres)
            _wymagaj_korekty_na_dzis(
                conn,
                deklaracja="JPK_V7K",
                okres_od=kw_od,
                okres_do=kw_do,
                cel_zlozenia=dane.cel_zlozenia,
                nadplata=_nadplata_v7k(conn, okres, dane),
                uzasadnienie=uzasadnienie,
            )
            _wymagaj_potwierdzonego_pliku(bajty, oczekiwany_sha256, okres, z_podgladu=True)
        return jpk_v7k.generuj(
            conn,
            cfg,
            okres,
            korekty=korekty,
            data_wytworzenia=data_wytworzenia,
            zwrot_termin=zwrot_termin,
            uzasadnienie=uzasadnienie,
        )


def _zachowaj_poprzedni_plik(sciezka: Path, bajty: bytes) -> None:
    """Plik JPK za rok ma stałą nazwę, więc ponowna generacja nadpisuje poprzednią treść. Plik mógł
    już pójść do urzędu, dlatego zanim nowa treść trafi na dysk, stare bajty zostają w pierwszej
    wolnej nazwie `{stem}-poprzedni-N.xml`. Główna nazwa zostaje bez zmian."""
    if not sciezka.exists():
        return
    stare = sciezka.read_bytes()
    if stare == bajty:
        return
    n = 1
    while (kopia := sciezka.with_name(f"{sciezka.stem}-poprzedni-{n}{sciezka.suffix}")).exists():
        n += 1
    zapisz_atomowo(kopia, stare)


def generuj_pkpir(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    rok: int,
    *,
    kontekst: Kontekst,
    data_wytworzenia: datetime | None = None,
) -> jpk_pkpir.WynikGeneracjiPKPIR:
    """Brama do generowania JPK_PKPiR — odpowiednik `generuj_v7m` wyżej.

    Generacja zostaje w `jpk.pkpir.generuj`, która niczego nie zapisuje.
    Ta funkcja istnieje z dwóch powodów, i drugi jest ważniejszy:

    1. Okno ma jedno wejście do operacji — tak jak przy JPK_V7M. Do tej
       pory `gui.polecenia.generuj_jpk_pkpir` wołało moduł domenowy
       wprost. CLI (`eliczydlo.__main__._polecenie_jpk_pkpir`, `jpk
       pkpir --rok`) było drugimi drzwiami do tej samej luki — przepięte
       na tę funkcję później, gdy `__main__.py` przestał być edytowany
       równolegle przez kogoś innego (patrz `test_cli_jpk_pkpir_dziennik
       .py`). Obie drogi prowadzą dziś tutaj.
    2. Plik JPK_PKPiR idzie na żądanie do urzędu skarbowego; po latach
       musi dać się odtworzyć, że i kiedy powstał oraz kto go zamówił.
       Wpis do dziennika zdarzeń robi więc ta funkcja, bo nie ma go gdzie zrobić niżej.

    Plik idzie przez `core.plik_wyniku.zapisz_wpis_z_plikiem`: wpis i bajty
    w jednej transakcji, plik na dysk dopiero po commicie. Gdy zapis padnie,
    wpis zostaje, a `PlikWynikuError` mówi wprost, że pliku nie ma i jak go
    ponowić (`eliczydlo plik ponow`). Odwrotna kolejność dawałaby wpis o
    dokumencie, którego nie ma, albo dokument bez wpisu."""
    with operacja(conn, kontekst):
        wynik = jpk_pkpir.generuj(
            conn,
            cfg,
            rok,
            data_wytworzenia=data_wytworzenia,
            nazwa_spolki=cfg.firma_nazwa if cfg.forma_prawna == "sp_cywilna" else None,
        )
        _zachowaj_poprzedni_plik(wynik.sciezka_xml, wynik.xml_bytes)
        zapisz_wpis_z_plikiem(
            conn,
            operacja="generacja_jpk_pkpir",
            encja="jpk_pkpir",
            sciezka=wynik.sciezka_xml,
            bajty=wynik.xml_bytes,
            dane_po={
                "rok": rok,
                "liczba_wierszy": len(wynik.dane.wiersze),
                "dochod": str(wynik.dane.dochod),
            },
        )
        return wynik


def generuj_st(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    rok: int,
    *,
    kontekst: Kontekst,
    data_wytworzenia: datetime | None = None,
) -> jpk_st.WynikGeneracjiST:
    """Brama do generowania JPK_ST(1) — odpowiednik `generuj_pkpir` wyżej,
    ten sam wzorzec z tego samego powodu.

    Generacja zostaje w `jpk.st.generuj`, która niczego nie zapisuje.
    Plik JPK_ST(1) idzie na żądanie do urzędu skarbowego razem z
    zeznaniem rocznym, więc wpis w dzienniku i zapis pliku robi TA funkcja,
    tak jak w `generuj_pkpir` (ta sama ścieżka przez `core.plik_wyniku`).

    CLI (`jpk st --rok`) nie woła `jpk.st.generuj` bezpośrednio: plik
    wygenerowany z terminala nie zostawiłby żadnego wpisu w dzienniku."""
    with operacja(conn, kontekst):
        wynik = jpk_st.generuj(
            conn,
            cfg,
            rok,
            data_wytworzenia=data_wytworzenia,
            nazwa_spolki=cfg.firma_nazwa if cfg.forma_prawna == "sp_cywilna" else None,
        )
        _zachowaj_poprzedni_plik(wynik.sciezka_xml, wynik.xml_bytes)
        zapisz_wpis_z_plikiem(
            conn,
            operacja="generacja_jpk_st",
            encja="jpk_st",
            sciezka=wynik.sciezka_xml,
            bajty=wynik.xml_bytes,
            dane_po={
                "rok": rok,
                "liczba_wierszy": len(wynik.dane.wiersze),
            },
        )
        return wynik


_TABELA_DEKLARACJI_PO_RODZAJU: dict[str, str] = {
    "JPK_V7M": "jpk_v7m_deklaracja",
    "JPK_V7K": "jpk_v7k_deklaracja",
}


def _wymagaj_zapisanego_pliku(conn: sqlite3.Connection, sciezka: Path, rodzaj: str, okres: str) -> None:
    """Podgląd i pobranie czytają plik z dysku. Gdy jego nowsza treść czeka w `plik_oczekujacy`, plik na dysku
    jest starszy niż ostatnia generacja, więc odmowa stoi przed odczytem. Tekst nie mówi o wysyłce, bo
    podgląd i pobranie nic nie wysyłają."""
    if zalegly_zapis(conn, sciezka):
        raise VatJpkError(
            f"Plik {rodzaj} za {okres} ({sciezka}) ma nowszą wersję, która nie została zapisana na dysku. "
            "Uruchom `eliczydlo plik ponow`, a potem otwórz podgląd albo pobierz plik ponownie.",
            kod="jpk.plik_zalegly_zapis",
        )


def sciezka_zapisanego_pliku(conn: sqlite3.Connection, okres: str, rodzaj: str) -> Path:
    """Ścieżka pliku JPK za `okres`, który program zapisał przy generacji. Czyta tylko wiersz deklaracji,
    więc strona oddaje dokładnie ten plik, który wyszedł z generacji, a nie plik wskazany przez wołającego."""
    tabela = _TABELA_DEKLARACJI_PO_RODZAJU.get(rodzaj)
    if tabela is None:
        raise VatJpkError(f"Nieznany rodzaj pliku JPK: {rodzaj!r}.", kod="jpk.rodzaj_nieznany")
    wiersz = conn.execute(f"SELECT sciezka_xml FROM {tabela} WHERE okres = ?", (okres,)).fetchone()
    if wiersz is None:
        raise VatJpkError(
            f"Za okres {okres} nie ma zapisanego pliku {rodzaj}. Najpierw zbuduj plik.",
            kod="jpk.brak_wygenerowanego",
        )
    sciezka = Path(wiersz[0])
    _wymagaj_zapisanego_pliku(conn, sciezka, rodzaj, okres)
    return sciezka


def sciezka_zapisanego_st(cfg: Konfiguracja, conn: sqlite3.Connection, rok: int) -> Path:
    """Ścieżka JPK_ST(1) za `rok`, który program zapisał przy generacji. Ścieżkę ustala ta usługa z roku
    (`jpk_st.sciezka_pliku`), nie wołający. Odmawia, gdy pliku nie ma na dysku albo jego nowsza treść czeka
    w `plik_oczekujacy`: wtedy plik na dysku jest starszy niż ostatnia generacja."""
    sciezka = jpk_st.sciezka_pliku(cfg, rok)
    if zalegly_zapis(conn, sciezka):
        raise VatJpkError(
            f"Plik JPK_ST za {rok} ({sciezka}) ma nowszą wersję, która nie została zapisana na dysku. "
            "W Centrum systemu > Diagnostyka naciśnij „Zapisz zaległe pliki” (albo uruchom `eliczydlo plik ponow`), a potem pobierz plik ponownie.",
            kod="jpk.plik_zalegly_zapis",
        )
    if not sciezka.is_file():
        raise VatJpkError(
            f"Za rok {rok} nie ma zapisanego JPK_ST. Najpierw zbuduj plik („Generuj JPK_ST” na ekranie VAT i JPK "
            f"albo `jpk st --rok {rok}`).",
            kod="jpk.brak_wygenerowanego",
        )
    return sciezka


def podglad_v7m_z_pliku(sciezka: Path) -> jpk_podglad.PodgladJPK:
    """Podgląd i kontrola pliku JPK_V7M wskazanego ścieżką (wygenerowanego
    przez program albo pobranego skądinąd). Czyta, niczego nie zapisuje."""
    return jpk_podglad.przejrz_jpk(sciezka.read_bytes(), nazwa_pliku=sciezka.name)


def podglad_v7m_z_bajtow(nazwa_pliku: str, bajty: bytes) -> jpk_podglad.PodgladJPK:
    """To samo z bajtów: okno w trybie zdalnym czyta plik po swojej stronie
    (serwer nie widzi dysku użytkownika) i przesyła treść, nie ścieżkę."""
    return jpk_podglad.przejrz_jpk(bajty, nazwa_pliku=nazwa_pliku)


def _odmowa_braku_pliku(rodzaj: str, okres: str, sciezka: str) -> VatJpkError:
    """Wiersz deklaracji wskazuje plik, którego nie ma na dysku (baza przeniesiona bez katalogu z JPK albo
    plik usunięty). Odmowa z instrukcją ponownej generacji, bo generacja zapisuje plik od nowa."""
    polecenie = f"jpk {rodzaj.removeprefix('JPK_').lower()} --okres {okres}"
    return VatJpkError(
        f"Za okres {okres} zapisany plik {rodzaj} ({Path(sciezka).name}) nie jest na dysku. "
        f"Wygeneruj {rodzaj} za {okres} ponownie („Generuj {rodzaj}” na ekranie VAT i JPK "
        f"albo `{polecenie}`).",
        kod="jpk.brak_wygenerowanego",
    )


def podglad_v7m_wygenerowanego(cfg: Konfiguracja, conn: sqlite3.Connection, okres: str) -> jpk_podglad.PodgladJPK:
    """Podgląd pliku wygenerowanego za `okres`: ścieżka pochodzi z wiersza
    `jpk_v7m_deklaracja`, nie od wołającego."""
    conn.row_factory = sqlite3.Row
    wiersz = conn.execute(
        "SELECT sciezka_xml FROM jpk_v7m_deklaracja WHERE okres = ?", (okres,)
    ).fetchone()
    if wiersz is None:
        raise VatJpkError(
            f"Za okres {okres} nie ma wygenerowanego JPK_V7M. Najpierw zbuduj plik "
            f"(„Generuj JPK_V7M” na ekranie VAT i JPK albo `jpk v7m --okres {okres}`).",
            kod="jpk.brak_wygenerowanego",
        )
    _wymagaj_zapisanego_pliku(conn, Path(wiersz["sciezka_xml"]), "JPK_V7M", okres)
    try:
        podglad = podglad_v7m_z_pliku(Path(wiersz["sciezka_xml"]))
    except OSError as blad:
        raise _odmowa_braku_pliku("JPK_V7M", okres, wiersz["sciezka_xml"]) from blad
    # Próg 95 % z art. 108c ust. 2 dotyczy każdej deklaracji, nie tylko zwrotu, więc udział idzie do podglądu zawsze.
    udzial = uslugi_rachunek_vat.udzial_mpp_okresu(cfg, conn, okres)
    return replace(podglad, udzial_108c=uslugi_rachunek_vat.opis_udzialu_108c(udzial))


def podglad_v7k_z_pliku(sciezka: Path) -> jpk_podglad.PodgladJPK:
    """Podgląd i kontrola pliku JPK_V7K wskazanego ścieżką (wygenerowanego
    przez program albo wgranego z dysku). Czyta, niczego nie zapisuje."""
    return jpk_podglad.przejrz_jpk(sciezka.read_bytes(), nazwa_pliku=sciezka.name)


def podglad_v7k_z_bajtow(nazwa_pliku: str, bajty: bytes) -> jpk_podglad.PodgladJPK:
    """Podgląd pliku JPK_V7K z bajtów: ten sam mechanizm co V7M (patrz
    `podglad_v7m_z_bajtow`), czyta też pliki za miesiące 1-2 kwartału bez
    części deklaracyjnej."""
    return jpk_podglad.przejrz_jpk(bajty, nazwa_pliku=nazwa_pliku)


def podglad_v7k_wygenerowanego(cfg: Konfiguracja, conn: sqlite3.Connection, okres: str) -> jpk_podglad.PodgladJPK:
    """Podgląd JPK_V7K wygenerowanego przez program za `okres`: ścieżka idzie
    z wiersza `jpk_v7k_deklaracja`, nie od wołającego (odpowiednik
    `podglad_v7m_wygenerowanego`)."""
    conn.row_factory = sqlite3.Row
    wiersz = conn.execute(
        "SELECT sciezka_xml, z_deklaracja FROM jpk_v7k_deklaracja WHERE okres = ?", (okres,)
    ).fetchone()
    if wiersz is None:
        raise VatJpkError(
            f"Za okres {okres} nie ma wygenerowanego JPK_V7K. Najpierw zbuduj plik "
            f"(„Generuj JPK_V7K” na ekranie VAT i JPK albo `jpk v7k --okres {okres}`).",
            kod="jpk.brak_wygenerowanego",
        )
    _wymagaj_zapisanego_pliku(conn, Path(wiersz["sciezka_xml"]), "JPK_V7K", okres)
    try:
        podglad = podglad_v7k_z_pliku(Path(wiersz["sciezka_xml"]))
    except OSError as blad:
        raise _odmowa_braku_pliku("JPK_V7K", okres, wiersz["sciezka_xml"]) from blad
    if not wiersz["z_deklaracja"]:
        # Plik za miesiąc 1 albo 2 kwartału nie niesie deklaracji, więc progu za ten okres nie pokazujemy.
        return podglad
    udzial = uslugi_rachunek_vat.udzial_mpp_okresu(cfg, conn, okres)
    return replace(podglad, udzial_108c=uslugi_rachunek_vat.opis_udzialu_108c(udzial))


def podglad_upo_z_pliku(sciezka: Path) -> jpk_podglad.PodgladUPO:
    """Podgląd UPO e-Deklaracji wskazanego ścieżką. Czyta, niczego nie zapisuje."""
    return jpk_podglad.przejrz_upo(sciezka.read_bytes(), nazwa_pliku=sciezka.name)


def podglad_upo_z_bajtow(nazwa_pliku: str, bajty: bytes) -> jpk_podglad.PodgladUPO:
    return jpk_podglad.przejrz_upo(bajty, nazwa_pliku=nazwa_pliku)


def _podglad_upo_wiersza(okres: str, srodowisko: str, sciezka_upo: str) -> jpk_podglad.PodgladUPO:
    """UPO z wiersza wysyłki. Brak pliku to odmowa z nazwą pliku i radą: katalog bywa przeniesiony albo plik
    usunięty, a surowy błąd systemu plików nie mówi, co zrobić."""
    try:
        return podglad_upo_z_pliku(Path(sciezka_upo))
    except OSError as blad:
        raise VatJpkError(
            f"UPO wysyłki za {okres} na bramkę {srodowisko} ({Path(sciezka_upo).name}) nie jest na dysku. "
            "Jeśli przeniesiono katalog z JPK, przywróć go. W przeciwnym razie "
            "w Centrum systemu > Diagnostyka naciśnij „Zapisz zaległe pliki” (albo uruchom `eliczydlo plik ponow`) "
            "i otwórz podgląd ponownie.",
            kod="jpk.brak_pliku_upo",
        ) from blad


def podglad_upo_wysylki(
    conn: sqlite3.Connection, okres: str, srodowisko: str = "prod"
) -> jpk_podglad.PodgladUPO | None:
    """Podgląd UPO za `okres` na bramkę `srodowisko`; `None`, gdy za ten okres nie ma
    jeszcze UPO (nie wysłano albo urząd nie przyjął). Gdy NAJNOWSZA wysyłka nie ma UPO
    (odrzucona albo nierozstrzygnięta), pokazuje UPO starszej wysyłki z uwagą o statusie
    najnowszej, a nie cicho jak o przyjętej.

    Domyślnie tylko `prod`: złożenie istnieje wyłącznie na bramce produkcyjnej.
    UPO testowe pokazuje się na jawne żądanie i zawsze z napisem `UWAGA_SRODOWISKO_TEST`.
    Wysyłki V7M czyta z `jpk_v7m_wysylka`, a gdy tam nie ma wiersza z UPO,
    z `jpk_v7k_wysylka` (podatnik kwartalny): tabela wynika z metody podatnika,
    a okres pliku jest w obu tych samym napisem, więc dwuetapowe czytanie
    nie zgaduje — jest pełnym przeglądem obu rejestrów."""
    jpk_bramka.sprawdz_srodowisko(srodowisko)
    conn.row_factory = sqlite3.Row
    for tabela in ("jpk_v7m_wysylka", "jpk_v7k_wysylka"):
        ostatnia = conn.execute(
            f"SELECT status, sciezka_upo FROM {tabela} "
            "WHERE okres = ? AND srodowisko = ? ORDER BY id DESC LIMIT 1",
            (okres, srodowisko),
        ).fetchone()
        if ostatnia is None:
            continue
        uwagi: list[str] = [] if srodowisko == "prod" else [UWAGA_SRODOWISKO_TEST]
        wiersz = ostatnia
        if ostatnia["sciezka_upo"] is None:
            # Najnowsza wysyłka nie ma UPO (odrzucona albo nierozstrzygnięta). Sam starszy
            # plik bez słowa mówiłby, że przyjęta jest ta najnowsza, więc uwaga mówi o niej.
            wiersz = conn.execute(
                f"SELECT status, sciezka_upo FROM {tabela} "
                "WHERE okres = ? AND srodowisko = ? AND sciezka_upo IS NOT NULL "
                "ORDER BY id DESC LIMIT 1",
                (okres, srodowisko),
            ).fetchone()
            if wiersz is None:
                continue
            uwagi.append(
                f"Ostatnia wysyłka za {okres} na bramkę {srodowisko} ma status „{ostatnia['status']}” "
                "i nie ma UPO. Poniżej UPO wcześniejszej wysyłki, która je ma; tamta wysyłka "
                "nie jest ostatnią."
            )
        upo = _podglad_upo_wiersza(okres, srodowisko, wiersz["sciezka_upo"])
        if uwagi:
            return replace(upo, uwaga="\n".join(uwagi))
        return upo
    return None
