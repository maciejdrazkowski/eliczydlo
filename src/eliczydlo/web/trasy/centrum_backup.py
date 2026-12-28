"""Centrum systemu — Backup — odpowiednik `gui/screens/centrum_backup.py`.

Dwa rodzaje czynności:

* LOKALNE (w procesie strony, bez sieci): utworzenie kopii zapasowej
  (retencja kasuje najstarsze zrzuty i strona pokazuje ich nazwy),
  sprawdzenie integralności bazy, próbne odtworzenie ostatniej kopii do
  katalogu próbnego pod `dane/`. Każda z tokenem jednorazowym.
* SIECIOWE (wysyłka do celów, wysyłka plików): strona NIE wykonuje
  `rclone` ani żadnego programu z configu — tylko ZLECA zadanie do
  kolejki (`kolejka.zlec`), a wykonuje je worker. Dane opuszczają maszynę,
  więc obie czynności wymagają pisemnego potwierdzenia. Ścieżka zrzutu do
  wysyłki nigdy nie pochodzi od użytkownika: formularz podaje NAZWĘ pliku,
  a trasa składa ścieżkę z listy kopii lokalnych tego podmiotu
  (`polecenia.sciezka_zrzutu_kopii`; nazwa spoza listy to odmowa).

Gotowość szyfrowania celu (`crypt_gotowy`) wymaga uruchomienia `rclone
listremotes`, czego strona nie robi — dlatego nie jest tu pokazywana jako
werdykt; sprawdza ją worker przy wysyłce.
"""

from __future__ import annotations

from fastapi import APIRouter, Form, Request
from fastapi.responses import Response

from eliczydlo.bledy import BackupError, KolejkaError
from eliczydlo.klienci import polecenia
from eliczydlo.uslugi import kolejka
from eliczydlo.uslugi.backup import opis_integralnosci
from eliczydlo.web import operacje
from eliczydlo.web.akcje import Wynik, potwierdz, uruchom
from eliczydlo.web.ekrany import Ekran, Kolumna, KontekstEkranu, otworz, strona_ekranu
from eliczydlo.web.trasy.zadania import fragment_zadania

router = APIRouter()
EKRAN = Ekran(klucz="centrum_backup", sciezka="/centrum/backup")

KOLUMNY_ZRZUTOW = (
    Kolumna("nazwa", "Plik"),
    Kolumna("data", "Data"),
    Kolumna("rozmiar", "Rozmiar", liczba=True),
    Kolumna("sha256", "SHA-256"),
)
KOLUMNY_CELOW = (
    Kolumna("nazwa", "Cel"),
    Kolumna("typ", "Typ"),
    Kolumna("aktywny", "Aktywny"),
    Kolumna("szyfrowanie", "Szyfrowanie"),
)

FRAZA_ODTWORZENIE = "SPRAWDZ ODTWORZENIE"
FRAZA_WYSYLKA = "WYSLIJ KOPIE"
FRAZA_PLIKI = "WYSLIJ PLIKI"


@router.get(EKRAN.sciezka)
def backup(request: Request) -> Response:
    with otworz(request, EKRAN) as kon:
        try:
            stan = polecenia.pobierz_stan_kopii_lokalny(kon.cfg, kon.conn, kontekst=kon.kontekst("backup"))
        except BackupError as blad:
            return strona_ekranu(request, kon, "centrum/backup.html", {"brak_konfiguracji": str(blad)})
        zrzuty = [
            {"nazwa": z.nazwa_pliku, "data": z.data_tekst, "rozmiar": z.rozmiar_tekst, "sha256": z.sha256}
            for z in stan.zrzuty
        ]
        cele = [
            {
                "nazwa": c.nazwa,
                "typ": c.typ,
                "aktywny": "tak" if c.aktywny else "NIE",
                "szyfrowanie": "wymagane" if c.szyfrowanie_wymagane else "niewymagane",
            }
            for c in stan.cele
        ]
        aktywnych = sum(1 for c in stan.cele if c.aktywny)
        kontekst = {
            "brak_konfiguracji": "",
            "zrzuty": zrzuty,
            "kolumny_zrzutow": KOLUMNY_ZRZUTOW,
            "kolumny_celow": KOLUMNY_CELOW,
            "cele": cele,
            "aktywnych_celow": aktywnych,
            "ostatnie_odtworzenie": stan.ostatnie_odtworzenie or "nigdy",
            "opcje_zrzutow": [(z.nazwa_pliku, f"{z.nazwa_pliku} ({z.data_tekst}, {z.rozmiar_tekst})") for z in stan.zrzuty],
            "fraza_odtworzenie": FRAZA_ODTWORZENIE,
            "fraza_wysylka": FRAZA_WYSYLKA,
            "fraza_pliki": FRAZA_PLIKI,
            "powod_kopie": polecenia.powod_wysylki_do_celow(kon.cfg),
            "powod_pliki": polecenia.powod_wysylki_plikow(kon.cfg),
            "tokeny": {nazwa: operacje.nowy_token() for nazwa in ("kopia", "integralnosc", "odtworzenie", "wysylka", "pliki")},
        }
    return strona_ekranu(request, kon, "centrum/backup.html", kontekst)


@router.post(f"{EKRAN.sciezka}/kopia")
def utworz_kopie(request: Request, token_operacji: str = Form("")) -> Response:
    def wykonaj(kon: KontekstEkranu) -> list[str]:
        zrzut, usuniete = polecenia.zrob_kopie_zapasowa(
            kon.cfg, kon.conn, kontekst=kon.kontekst("strona: kopia zapasowa")
        )
        linie = [f"Utworzono kopię {zrzut.nazwa_pliku} ({zrzut.rozmiar_tekst}, sha256 {zrzut.sha256})."]
        if usuniete:
            linie.append("Retencja usunęła stare kopie: " + ", ".join(usuniete) + ".")
        else:
            linie.append("Retencja nie usunęła żadnej kopii.")
        return linie

    # Bez zwolnienia tokenu: zrzut i wpis w dzienniku są zatwierdzone przed retencją, więc jej błąd zostaje po
    # zapisanej kopii. Formularz ma tylko token, a zwolnienie pozwoliłoby ponowić zrzut tym tokenem i dostać drugą kopię.
    return uruchom(
        request,
        EKRAN,
        operacja="backup_kopia",
        tytul="Kopia zapasowa",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka,
        skrot_danych=True,
    )


@router.post(f"{EKRAN.sciezka}/integralnosc")
def sprawdz_integralnosc(request: Request, token_operacji: str = Form("")) -> Response:
    def wykonaj(kon: KontekstEkranu) -> str | Wynik:
        wynik = polecenia.sprawdz_integralnosc_bazy(kon.cfg, kon.conn, kontekst=kon.kontekst("strona: integralność bazy"))
        if wynik == "ok":
            return opis_integralnosci(wynik)
        # Uszkodzona baza to ostrzeżenie: każda linia opisu idzie osobnym wierszem, a nie jednym akapitem.
        return Wynik(linie=tuple(opis_integralnosci(wynik).splitlines()), ostrzezenia=True)

    # Bez zwolnienia tokenu: formularz nie ma pól, więc poprawionych danych z tym tokenem nie ma. Odmowa zostaje
    # wynikiem tokenu, a ponowne sprawdzenie idzie z nowym tokenem strony.
    return uruchom(
        request,
        EKRAN,
        operacja="backup_integralnosc",
        tytul="Integralność bazy",
        token=token_operacji,
        wykonaj=wykonaj,
        skrot_danych=True,
    )


@router.post(f"{EKRAN.sciezka}/odtworzenie")
def testuj_odtworzenie(request: Request, token_operacji: str = Form(""), potwierdzenie: str = Form("")) -> Response:
    def wykonaj(kon: KontekstEkranu) -> list[str]:
        potwierdz(potwierdzenie, FRAZA_ODTWORZENIE)
        # Katalog próbny zakłada i kasuje usługa (jak w CLI i oknie), więc strona go nie podaje.
        wynik = polecenia.testuj_odtworzenie_kopii(
            kon.cfg, kon.conn, kontekst=kon.kontekst("strona: próbne odtworzenie kopii")
        )
        linie = [
            f"Próbne odtworzenie {'UDANE' if wynik.udane else 'NIEUDANE'}: integralność {wynik.integralnosc}, "
            f"migracje {wynik.migracje}. Kopia próbna została usunięta po sprawdzeniu.",
        ]
        if wynik.rozbieznosci:
            linie.append("Rozbieżności: " + "; ".join(wynik.rozbieznosci))
        if wynik.zrodlo_nieczytelne:
            linie.append("Bazy źródłowej nie dało się odczytać, więc porównania z nią nie było: " + wynik.zrodlo_nieczytelne)
        if wynik.migracje_nieznane_tej_instalacji:
            linie.append("Zrzut jest NOWSZY niż ten program (migracje: " + ", ".join(wynik.migracje_nieznane_tej_instalacji) + ").")
        return linie

    return uruchom(
        request,
        EKRAN,
        operacja="backup_odtworzenie",
        tytul="Próbne odtworzenie",
        token=token_operacji,
        odmowa_zwalnia_token=True,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka,
        skrot_danych=True,
    )


@router.post(f"{EKRAN.sciezka}/wyslij")
def wyslij_kopie(
    request: Request, token_operacji: str = Form(""), zrzut: str = Form(""), potwierdzenie: str = Form("")
) -> Response:
    with otworz(request, EKRAN) as kon:
        try:
            potwierdz(potwierdzenie, FRAZA_WYSYLKA)
            powod = polecenia.powod_wysylki_do_celow(kon.cfg)
            if powod:
                raise ValueError(powod)
            stan = polecenia.pobierz_stan_kopii_lokalny(kon.cfg, kon.conn, kontekst=kon.kontekst("backup: wysyłka"))
            sciezka = polecenia.sciezka_zrzutu_kopii(kon.cfg, stan.zrzuty, zrzut)
        except (ValueError, BackupError) as blad:
            return fragment_zadania(request, None, blad=str(blad))
        try:
            zadanie = kolejka.zlec(
                kon.conn,
                operacje.sprawdz_token(token_operacji),
                "backup_wyslij",
                {"zrzut": str(sciezka)},
                kontekst=kon.kontekst("strona: wysyłka kopii do celów"),
            )
        except KolejkaError as blad:
            if blad.kod == "kolejka.konflikt_tokenu":
                return fragment_zadania(request, None, blad=str(blad), status=409)
            return fragment_zadania(request, None, blad=str(blad), status=400)
    return fragment_zadania(request, zadanie)


@router.post(f"{EKRAN.sciezka}/pliki")
def wyslij_pliki(request: Request, token_operacji: str = Form(""), potwierdzenie: str = Form("")) -> Response:
    with otworz(request, EKRAN) as kon:
        try:
            potwierdz(potwierdzenie, FRAZA_PLIKI)
            powod = polecenia.powod_wysylki_plikow(kon.cfg)
            if powod:
                raise ValueError(powod)
        except ValueError as blad:
            return fragment_zadania(request, None, blad=str(blad))
        try:
            zadanie = kolejka.zlec(
                kon.conn,
                operacje.sprawdz_token(token_operacji),
                "backup_pliki",
                {},
                kontekst=kon.kontekst("strona: wysyłka plików do celów"),
            )
        except KolejkaError as blad:
            if blad.kod == "kolejka.konflikt_tokenu":
                return fragment_zadania(request, None, blad=str(blad), status=409)
            return fragment_zadania(request, None, blad=str(blad), status=400)
    return fragment_zadania(request, zadanie)
