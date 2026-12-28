"""Ekran „Faktura zaliczkowa i rozliczeniowa” (ZAL i ROZ).

Strona zleca wystawienie przez kolejkę (`faktura_zaliczkowa`), tak jak kreator FV: wysyłka do KSeF
idzie wyłącznie przez workera, środowisko bierze z sesji. Odmowa rodzaju, potwierdzenia i danych formularza
(kwota, daty, numer zaliczki, termin spółki) wychodzi PRZED kolejką (`klienci.polecenia.sprawdz_zaliczke_z_formularza`),
z kodem 400, i nie zużywa tokenu. Ten sam adapter co okno i CLI wystawia (`wystaw_zaliczke_z_formularza`); błąd,
który pada dopiero po tym sprawdzeniu, zostaje w zadaniu pod tym tokenem.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import Response

from eliczydlo.bledy import KolejkaError
from eliczydlo.klienci import polecenia
from eliczydlo.uslugi import kolejka
from eliczydlo.web import operacje
from eliczydlo.web.ekrany import Ekran, dostepny, otworz, rok_z_napisu, sprawdz_potwierdzenie, strona_ekranu
from eliczydlo.web.ekrany_gui import TOR_KPIR, TOR_KSIEGI_HANDLOWE
from eliczydlo.web.formaty import ODMOWY_DOMENOWE, opis_odmowy
from eliczydlo.web.okres_miesiaca import odpowiedz_wyniku
from eliczydlo.web.srodowisko_ksef import srodowisko_ksef
from eliczydlo.web.trasy.zadania import fragment_zadania

router = APIRouter()
EKRAN = Ekran(klucz="faktury_zaliczkowe", sciezka="/faktury-zaliczkowe", pokrywa=())

_RODZAJE = {"ZAL": "faktura zaliczkowa", "ROZ": "faktura rozliczeniowa"}


def _fraza(srodowisko: str, nip: str) -> str:
    """Fraza wysyłki z NIP nabywcy bez myślników i spacji, jak każe etykieta formularza. Pole bywa z myślnikami,
    więc fraza bierze z niego same cyfry; zgodność z tym, co człowiek wpisze, sprawdza `sprawdz_potwierdzenie`."""
    cyfry = "".join(znak for znak in nip if znak.isdigit())
    return f"WYSLIJ {srodowisko.upper()} {cyfry}".rstrip()


@router.get(EKRAN.sciezka)
def strona(request: Request) -> Response:
    with otworz(request, EKRAN) as kon:
        kpir = dostepny(TOR_KPIR, kon.cfg)
        widok: dict[str, Any] = {
            "tor_kpir": kpir,
            "zaliczki_bez_przychodu": polecenia.lista_zaliczek_bez_przychodu(
                kon.cfg, kon.conn, kontekst=kon.kontekst("strona: faktury zaliczkowe, zaliczki do przychodu")
            )
            if kpir
            else [],
            "zaliczki_z_przychodem": polecenia.lista_zaliczek_z_przychodem(
                kon.cfg, kon.conn, kontekst=kon.kontekst("strona: faktury zaliczkowe, zaliczki do cofnięcia")
            )
            if kpir
            else [],
            "token_wykonania": operacje.nowy_token(),
            "token_cofniecia": operacje.nowy_token(),
            "rok": kon.rok_biezacy,
            "token_wystawu": operacje.nowy_token(),
            "srodowisko": srodowisko_ksef(kon.sesja, kon.cfg),
        }
        return strona_ekranu(request, kon, "faktury_zaliczkowe/strona.html", widok)


@router.post("/faktury-zaliczkowe/wykonanie")
def wykonanie(
    request: Request,
    token_operacji: str = Form(""),
    zaliczka: list[str] = Form([]),
    data_wykonania: str = Form(""),
) -> Response:
    """Przychód z zaliczek, które razem pokryły całe zamówienie (`faktury wykonanie-zaliczki`). Zaznaczone
    zaliczki idą do usługi jedną krotką, tak jak w CLI. Dzień wykonania podaje użytkownik; zaliczkę częściową,
    rozliczoną albo już ujętą odrzuca usługa."""
    if not zaliczka or not all(pole.strip().isdigit() for pole in zaliczka):
        raise HTTPException(status_code=400, detail="Wybierz fakturę zaliczkową.")
    try:
        dzien = date.fromisoformat(data_wykonania.strip())
    except ValueError as blad:
        raise HTTPException(status_code=400, detail="Podaj dzień wykonania zamówienia w formacie RRRR-MM-DD.") from blad
    numery = tuple(int(pole) for pole in zaliczka)
    klucz = ",".join(str(numer) for numer in numery)
    operacje.sprawdz_token(token_operacji)
    with otworz(request, EKRAN) as kon:

        def wykonaj() -> dict[str, str]:
            wynik = polecenia.zaksieguj_wykonanie_zaliczki(
                kon.cfg,
                kon.conn,
                numery,
                data_wykonania=dzien,
                kontekst=kon.kontekst(f"strona: wykonanie zamówienia z zaliczek (id {klucz})"),
            )
            nazwy = ", ".join(w.numer for w in wynik.zaliczki)
            return {
                "tekst": f"Przychód z zaliczek {nazwy} zapisany w KPiR w dniu {dzien.isoformat()}: "
                f"{wynik.netto} zł netto."
            }

        # Odmowa usługi pada przed pierwszym zapisem albo w transakcji, która się cofa, więc token wolno zwolnić.
        # Eksport po zapisie wychodzi jako BazaError i ten wyjątek token zostawia zajęty.
        wynik, stan = operacje.jednorazowo(
            kon.ust,
            f"zaliczka_wykonanie:{klucz}",
            token_operacji,
            wykonaj,
            skrot_danych=request.state.skrot_danych,
            odmowa_zwalnia_token=True,
        )
    return odpowiedz_wyniku(request, "Wykonanie zamówienia", wynik, stan)


@router.post("/faktury-zaliczkowe/cofnij-wykonanie")
def cofnij_wykonanie(
    request: Request,
    token_operacji: str = Form(""),
    zaliczka: str = Form(""),
    powod: str = Form(""),
    potwierdzam: str = Form(""),
) -> Response:
    """Cofnięcie pomyłkowego wykonania zaliczki (`faktury cofnij-wykonanie`): storno przychodu w KPiR z powodem.
    Bez zaznaczonego potwierdzenia odmowa idzie przed tokenem i zapisem. Odmowy powodu i miesiąca wydaje usługa,
    tak samo jak w CLI i oknie."""
    if not zaliczka.strip().isdigit():
        raise HTTPException(status_code=400, detail="Wybierz zaliczkę, której wykonanie cofasz.")
    if potwierdzam != "tak":
        raise HTTPException(
            status_code=400,
            detail="Potwierdź cofnięcie zaznaczeniem pola: wpis zostaje, a storno idzie w KPiR.",
        )
    numer = int(zaliczka)
    operacje.sprawdz_token(token_operacji)
    with otworz(request, EKRAN) as kon:

        def wykonaj() -> dict[str, str]:
            wynik = polecenia.cofnij_wykonanie_zaliczki(
                kon.cfg,
                kon.conn,
                numer,
                powod,
                kontekst=kon.kontekst(f"strona: cofnięcie wykonania zaliczki (id {numer})"),
            )
            return {
                "tekst": f"Cofnięto wykonanie zaliczki {wynik.numer}: storno {wynik.netto} zł netto w KPiR, "
                f"miesiąc {wynik.miesiac}."
            }

        # Odmowa usługi pada przed zapisem, więc token wolno zwolnić, tak jak przy wykonaniu.
        wynik, stan = operacje.jednorazowo(
            kon.ust,
            f"zaliczka_cofniecie:{numer}",
            token_operacji,
            wykonaj,
            skrot_danych=request.state.skrot_danych,
            odmowa_zwalnia_token=True,
        )
    return odpowiedz_wyniku(request, "Cofnięcie wykonania zamówienia", wynik, stan)


@router.post("/faktury-zaliczkowe/wystaw")
def wystaw(
    request: Request,
    token_operacji: str = Form(""),
    potwierdzenie: str = Form(""),
    rodzaj: str = Form(""),
    rok: str = Form(""),
    nabywca_nip: str = Form(""),
    nabywca_nazwa: str = Form(""),
    nabywca_adres_l1: str = Form(""),
    nabywca_adres_l2: str = Form(""),
    sprzedawca_adres_l1: str = Form(""),
    sprzedawca_adres_l2: str = Form(""),
    miejsce: str = Form(""),
    data_wystawienia: str = Form(""),
    data_sprzedazy: str = Form(""),
    tryb_vat: str = Form(""),
    pozycja_nazwa: str = Form(""),
    pozycja_ilosc: str = Form("1"),
    pozycja_jm: str = Form("szt"),
    pozycja_cena_netto: str = Form(""),
    pozycja_stawka_vat: str = Form(""),
    kwota_zaplaty: str = Form(""),
    stawka_zaliczki: str = Form(""),
    data_otrzymania: str = Form(""),
    forma_zaplaty: str = Form(""),
    zaliczki: str = Form(""),
    termin: str = Form(""),
    gtu: str = Form(""),
    tp: str = Form(""),
    zalacznik_15: str = Form(""),
    usluga_budowlana: str = Form(""),
    usluga_art19a_5pkt4: str = Form(""),
    usluga_art19a_ust3_4: str = Form(""),
    usluga_okresowa: str = Form(""),
    okres_od: str = Form(""),
    okres_do: str = Form(""),
    jst: str = Form(""),
    jst_nip: str = Form(""),
    jst_nazwa: str = Form(""),
    gv: str = Form(""),
    gv_nip: str = Form(""),
    gv_nazwa: str = Form(""),
    potwierdzam_9a: str = Form(""),
    potwierdzam_przesuniecie_oss: str = Form(""),
) -> Response:
    """Krok 2 kreatora: zlecenie wystawienia ZAL albo ROZ workerowi. Odmowa rodzaju, potwierdzenia i danych
    formularza wychodzi PRZED kolejką, z kodem 400, i nie zużywa tokenu. Błąd, który pada dopiero po tym
    sprawdzeniu, zostaje w zadaniu pod tym tokenem (stan `blad`). Strona nie wpisuje własnej wartości w pole,
    także pustego trybu VAT ani daty sprzedaży ZAL."""
    token = operacje.sprawdz_token(token_operacji)
    if rodzaj not in _RODZAJE:
        raise HTTPException(status_code=400, detail="Rodzaj: ZAL (zaliczka) albo ROZ (rozliczenie).")
    with otworz(request, EKRAN) as kon:
        rok_wartosc = rok_z_napisu(rok, kon.rok_biezacy)
        srodowisko = srodowisko_ksef(kon.sesja, kon.cfg)
        sprawdz_potwierdzenie(potwierdzenie, _fraza(srodowisko, nabywca_nip))
        # Sprzedawca (NIP, nazwa) idzie z konfiguracji w adapterze; tu tylko nagłówek formularza,
        # w zestawie pól, który adapter przyjmuje (nieznane pole to odmowa).
        pola = {
            "data_wystawienia": data_wystawienia,
            "data_sprzedazy": data_sprzedazy,
            "miejsce_wystawienia": miejsce,
            "sprzedawca_adres_l1": sprzedawca_adres_l1,
            "sprzedawca_adres_l2": sprzedawca_adres_l2,
            "nabywca_nazwa": nabywca_nazwa,
            "nabywca_adres_l1": nabywca_adres_l1,
            "nabywca_adres_l2": nabywca_adres_l2,
            "tryb_vat": tryb_vat,
            "usluga_budowlana": usluga_budowlana == "tak",
            "usluga_art19a_5pkt4": usluga_art19a_5pkt4 == "tak",
            "usluga_art19a_ust3_4": usluga_art19a_ust3_4 == "tak",
            "usluga_okresowa": usluga_okresowa == "tak",
            "okres_od": okres_od.strip(),
            "okres_do": okres_do.strip(),
            "jst": jst.strip(),
            "jst_nip": jst_nip.strip(),
            "jst_nazwa": jst_nazwa.strip(),
            "gv": gv.strip(),
            "gv_nip": gv_nip.strip(),
            "gv_nazwa": gv_nazwa.strip(),
        }
        pozycje = [
            {
                "nazwa": pozycja_nazwa,
                "ilosc": pozycja_ilosc,
                "jm": pozycja_jm,
                "cena_netto": pozycja_cena_netto,
                "stawka_vat": pozycja_stawka_vat,
                "zalacznik_15": zalacznik_15 == "tak",
            }
        ]
        parametry: dict[str, Any] = {
            "rodzaj": rodzaj,
            "rok": rok_wartosc,
            "nabywca_nip": nabywca_nip,
            "srodowisko": srodowisko,
            "pola": pola,
            "pozycje": pozycje,
            "tp": tp == "tak",
            # Potwierdzenie art. 9a z formularza; bez zaznaczenia usługa odmawia dla pracodawcy przed numerem.
            "potwierdzono_9a": potwierdzam_9a == "tak",
        }
        # Bez zaznaczenia przesunięcie progu OSS odmawia z adaptera; pole nie trafia do zadania, dopóki nie jest "tak".
        if potwierdzam_przesuniecie_oss == "tak":
            parametry["potwierdzono_przesuniecie_progu_oss"] = True
        if gtu.strip():
            parametry["gtu"] = gtu.strip()
        # Forma zapłaty wybiera konto wpłaty w księgach spółki; pusta idzie bez wartości, a adapter odmawia.
        if forma_zaplaty.strip():
            parametry["forma_zaplaty"] = forma_zaplaty.strip()
        if rodzaj == "ZAL":
            # Pusta kwota, stawka albo data otrzymania nie dostaje wartości zastępczej (data wystawienia
            # to nie data otrzymania zapłaty): pola nie ma w zadaniu, a odmawia sprawdzenie przed kolejką.
            pola_zaliczki = {
                "kwota_zaplaty": kwota_zaplaty,
                "stawka": stawka_zaliczki,
                "data_otrzymania": data_otrzymania,
            }
            parametry.update({nazwa: wartosc for nazwa, wartosc in pola_zaliczki.items() if wartosc})
        else:
            # Puste pole opcjonalne nie trafia do zadania: kolejka odrzuca pusty napis w polu `str?`. Termin płatności
            # idzie tylko z ROZ: do XML i do rozrachunku spółki. Spółka i ROZ z art. 19a odmawiają bez niego już
            # w sprawdzeniu przed kolejką, a ROZ bez art. 19a u JDG wychodzi bez terminu w XML.
            pola_rozliczenia = {"zaliczki": zaliczki, "termin": termin.strip()}
            parametry.update({nazwa: wartosc for nazwa, wartosc in pola_rozliczenia.items() if wartosc.strip()})
        # Dane formularza sprawdza się przed kolejką: odmowa nie zużywa tokenu, więc poprawiony formularz wysyła się
        # tym samym tokenem. Gdy token ma już zadanie, `zlec` sam zwraca je albo konflikt; wtedy nie sprawdzamy
        # ponownie, bo po wykonaniu zaliczka bywa już rozliczona, a to nie błąd danych.
        if kolejka.stan(kon.conn, token) is None:
            try:
                polecenia.sprawdz_zaliczke_z_formularza(
                    kon.cfg,
                    kon.conn,
                    rok=rok_wartosc,
                    rodzaj=rodzaj,
                    nabywca_nip=nabywca_nip,
                    srodowisko=srodowisko,
                    pola=pola,
                    pozycje=pozycje,
                    kwota_zaplaty=kwota_zaplaty,
                    stawka=stawka_zaliczki,
                    data_otrzymania=data_otrzymania,
                    zaliczki=zaliczki,
                    termin=termin.strip() if rodzaj == "ROZ" else "",
                    gtu=gtu.strip(),
                    potwierdzono_9a=potwierdzam_9a == "tak",
                )
            except ODMOWY_DOMENOWE as blad:
                raise HTTPException(status_code=400, detail=opis_odmowy(blad)) from blad
        try:
            zadanie = kolejka.zlec(
                kon.conn,
                token,
                "faktura_zaliczkowa",
                parametry,
                kontekst=kon.kontekst(f"strona: {_RODZAJE[rodzaj]} dla NIP {nabywca_nip} ({srodowisko})"),
            )
        except KolejkaError as blad:
            status = 409 if blad.kod == "kolejka.konflikt_tokenu" else 400
            return fragment_zadania(request, None, blad=str(blad), status=status)
    return fragment_zadania(request, zadanie)
