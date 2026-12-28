"""Nabycia towarów z UE (WNT), import towarów rozliczany w deklaracji (art. 33a)
i dowody wywozu dla dostaw ze stawką 0 %. Wejście do rejestru VAT: JEDNA
funkcja dla wiersza poleceń, okna i strony (reguła 4 `AGENTS.md`).

Dane przychodzą jako napisy z formularza (przecinek albo kropka w kwotach,
RRRR-MM-DD w datach); parsowanie jest tu, liczenie i zapis w
`rejestr_vat.nabycie`. Odmowy walidacji padają przed zapisem.
"""

from __future__ import annotations

import sqlite3
from datetime import date
from decimal import Decimal

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.core.kwoty import parsuj_kwote, parsuj_proporcje_ulamek
from eliczydlo.core.transakcja import transakcja
from eliczydlo.podatki.momenty import obowiazek_wdt
from eliczydlo.rejestr_vat import model as rv_model
from eliczydlo.rejestr_vat import nabycie as rv_nabycie
from eliczydlo.uslugi import vat_ue as uslugi_vat_ue
from eliczydlo.uslugi.prawo_odliczenia import Wybor, data_zaplaty_nie_z_przyszlosci, prawo_do_odliczenia
from eliczydlo.uslugi.wejscie import operacja

def _data(nazwa: str, tekst: str) -> date:
    try:
        return date.fromisoformat((tekst or "").strip())
    except ValueError:
        raise NieprawidloweDaneError(
            f"{nazwa}: {tekst!r} nie jest datą w postaci RRRR-MM-DD.", kod="rejestr_vat.nabycie_dane"
        ) from None


def _opcjonalna_kwota(tekst: str | None) -> Decimal | None:
    if tekst is None or not tekst.strip():
        return None
    return parsuj_kwote(tekst)


def _opcjonalna_proporcja(tekst: str | None) -> Decimal | None:
    """Proporcja szacunkowa (art. 90 ust. 8) jako ułamek, tak jak `--proporcja`; pusta to brak."""
    if tekst is None or not tekst.strip():
        return None
    return parsuj_proporcje_ulamek(tekst)


def _srodek(tekst: str | None) -> bool | None:
    """Wybór `tak` albo `nie` z formularza. None, gdy nie podano: wiersz zapisze się bez wyboru, a JPK za
    jego okres odmawia (program nie zgaduje, czy to środek trwały)."""
    if tekst is None or not tekst.strip():
        return None
    wartosc = tekst.strip().lower()
    if wartosc not in ("tak", "nie"):
        raise NieprawidloweDaneError(
            f"środek trwały {tekst!r}: wpisz tak albo nie.", kod="rejestr_vat.nabycie_srodek"
        )
    return wartosc == "tak"


def _opcjonalna_data(nazwa: str, tekst: str | None) -> date | None:
    if tekst is None or not tekst.strip():
        return None
    return _data(nazwa, tekst)


def _data_zaplaty(tekst: str | None) -> date | None:
    """Data zapłaty nabycia; pusta to brak. Data z przyszłości odmawia wspólną funkcją z `uslugi.prawo_odliczenia`."""
    return data_zaplaty_nie_z_przyszlosci(_opcjonalna_data("Data zapłaty", tekst))


def _podstawa_proporcji(wybor: Wybor) -> str | None:
    """Źródło proporcji 100 % albo 0 % (art. 90) zapisuje się przy prawie `pelne` albo `brak`, bo korekta roczna
    czyta je stamtąd. Przy częściowym prawie proporcja i jej źródło nie idą do nabycia."""
    return wybor.podstawa if wybor.prawo in ("pelne", "brak") else None


def _przyczyna_od_wystawienia(tekst: str | None) -> bool | None:
    """Odpowiedź `tak` albo `nie` z formularza. None, gdy nie podano: korekta odmawia z kodem, bo okres zależy od niej."""
    if tekst is None or not tekst.strip():
        return None
    wartosc = tekst.strip().lower()
    if wartosc not in ("tak", "nie"):
        raise NieprawidloweDaneError(
            f"przyczyna od wystawienia {tekst!r}: wpisz tak albo nie.", kod="rejestr_vat.nabycie_korekta_przyczyna"
        )
    return wartosc == "tak"


def _wymagany_srodek(tekst: str | None) -> bool:
    """Przy zapisie nabycia wybór jest obowiązkowy: bez niego nie wiadomo, czy K_40/K_41 czy K_42/K_43."""
    wybor = _srodek(tekst)
    if wybor is None:
        raise NieprawidloweDaneError(
            "Podaj, czy nabycie jest środkiem trwałym: tak idzie do K_40/K_41, nie do K_42/K_43.",
            kod="rejestr_vat.nabycie_srodek",
        )
    return wybor


def zapisz_wnt(
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    dowod: str,
    nazwa_dostawcy: str,
    kraj_dostawcy: str,
    nr_vat_dostawcy: str,
    data_dostawy: str,
    data_wystawienia: str,
    waluta: str,
    kwota: str,
    stawka_vat: str,
    odliczenie: str | None,
    kurs: str | None = None,
    tabela_nbp: str | None = None,
    proporcja_szacunkowa: str | None = None,
    srodek_trwaly: str | None = None,
    potwierdzono_korekte_jpk: bool = False,
    data_zaplaty: str | None = None,
) -> rv_nabycie.WynikNabycia:
    """WNT: faktura dostawcy z państwa UE trafia do rejestru VAT po obu stronach
    (K_23/K_24 i K_42/K_43 wg prawa do odliczenia) oraz do informacji VAT-UE (grupa 2).
    `data_zaplaty` (RRRR-MM-DD, pusta to brak) decyduje przy metodzie kasowej, czy zakup z prawem do odliczenia wolno wpisać."""
    with operacja(conn, kontekst):
        dostawa = _data("Data dostawy", data_dostawy)
        wystawienie = _data("Data wystawienia", data_wystawienia)
        wybor = prawo_do_odliczenia(
            conn,
            odliczenie,
            obowiazek_wdt(dostawa, wystawienie).year,
            proporcja_szacunkowa=_opcjonalna_proporcja(proporcja_szacunkowa),
        )
        return rv_nabycie.zapisz_wnt(
            conn,
            podstawa_proporcji=_podstawa_proporcji(wybor),
            dowod=dowod,
            nazwa_dostawcy=nazwa_dostawcy,
            kraj_dostawcy=kraj_dostawcy,
            nr_vat_dostawcy=nr_vat_dostawcy,
            data_dostawy=dostawa,
            data_wystawienia=wystawienie,
            waluta=waluta,
            kwota=parsuj_kwote(kwota),
            stawka_vat=stawka_vat,
            prawo_do_odliczenia=wybor.prawo,
            proporcja=wybor.proporcja,
            udzial_pojazdu=wybor.udzial,
            kurs=_opcjonalna_kwota(kurs),
            tabela_nbp=tabela_nbp,
            srodek_trwaly=_wymagany_srodek(srodek_trwaly),
            potwierdzono_korekte_jpk=potwierdzono_korekte_jpk,
            data_zaplaty=_data_zaplaty(data_zaplaty),
        )


def zapisz_import(
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    dowod: str,
    nazwa_dostawcy: str,
    data_dopuszczenia: str,
    kwota: str,
    stawka_vat: str,
    odliczenie: str | None,
    proporcja_szacunkowa: str | None = None,
    srodek_trwaly: str | None = None,
    potwierdzono_korekte_jpk: bool = False,
    data_zaplaty: str | None = None,
) -> rv_nabycie.WynikNabycia:
    """Import towarów rozliczany w deklaracji, w złotych z dokumentu celnego: K_25/K_26 i K_42/K_43 wg prawa do odliczenia.
    `data_zaplaty` (RRRR-MM-DD, pusta to brak) decyduje przy metodzie kasowej, czy zakup z prawem do odliczenia wolno wpisać."""
    with operacja(conn, kontekst):
        dopuszczenie = _data("Data dopuszczenia", data_dopuszczenia)
        wybor = prawo_do_odliczenia(
            conn,
            odliczenie,
            dopuszczenie.year,
            proporcja_szacunkowa=_opcjonalna_proporcja(proporcja_szacunkowa),
        )
        return rv_nabycie.zapisz_import(
            conn,
            podstawa_proporcji=_podstawa_proporcji(wybor),
            dowod=dowod,
            nazwa_dostawcy=nazwa_dostawcy,
            data_dopuszczenia=dopuszczenie,
            kwota=parsuj_kwote(kwota),
            stawka_vat=stawka_vat,
            prawo_do_odliczenia=wybor.prawo,
            proporcja=wybor.proporcja,
            udzial_pojazdu=wybor.udzial,
            srodek_trwaly=_wymagany_srodek(srodek_trwaly),
            potwierdzono_korekte_jpk=potwierdzono_korekte_jpk,
            data_zaplaty=_data_zaplaty(data_zaplaty),
        )


def ustaw_odliczenie(
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    nabycie_id: int,
    odliczenie: str | None,
    proporcja_szacunkowa: str | None = None,
    srodek_trwaly: str | None = None,
    data_zaplaty: str | None = None,
) -> str:
    """Prawo do odliczenia dla nabycia zapisanego bez niego (sprzed wyboru przy zapisie) albo zmiana. `data_zaplaty`
    (pusta to brak) zapisuje się na dokumencie; bez niej zostaje zapisana. Odmowa przy metodzie kasowej pada tylko,
    gdy VAT do odliczenia rośnie; zmiana zmniejszająca odliczenie przechodzi bez daty.

    Zwraca zdanie o złożonym JPK, który zmiana obejmuje, albo pusty tekst. Ta sama funkcja dla CLI, okna i strony."""
    with operacja(conn, kontekst):
        wybor = prawo_do_odliczenia(
            conn,
            odliczenie,
            rv_nabycie.rok_obowiazku(conn, nabycie_id),
            proporcja_szacunkowa=_opcjonalna_proporcja(proporcja_szacunkowa),
        )
        # Wycofane nabycie odmawia przed wymogiem wyboru środka trwałego, więc użytkownik dostaje prawdziwy powód.
        rv_nabycie.sprawdz_aktywne(conn, nabycie_id=nabycie_id)
        okresy = rv_nabycie.ustaw_odliczenie(
            conn,
            nabycie_id=nabycie_id,
            podstawa_proporcji=_podstawa_proporcji(wybor),
            prawo_do_odliczenia=wybor.prawo,
            proporcja=wybor.proporcja,
            udzial_pojazdu=wybor.udzial,
            srodek_trwaly=_wymagany_srodek(srodek_trwaly),
            data_zaplaty=_data_zaplaty(data_zaplaty),
        )
        zlozone = [okres for okres in okresy if rv_model.jpk_blokuje_wiersz(conn, okres)]
    if not zlozone:
        return ""
    return (
        f" JPK za {', '.join(zlozone)} jest już złożony albo wysłany: zmiana dotrze do niego dopiero korektą, którą składa "
        "się ręcznie."
    )


def usun_nabycie(conn: sqlite3.Connection, *, kontekst: Kontekst, nabycie_id: int) -> str:
    """Usuwa nabycie zapisane po błędzie (np. z numerem dostawcy, którego VAT-UE nie przyjmie). Odmowa, gdy za
    jego okres złożono informację VAT-UE albo JPK: wtedy drogą jest `wycofaj_nabycie`. Informacja VAT-UE blokuje tylko WNT.
    Zwraca okres, za który nabycie było."""
    # Sprawdzenia i DELETE w jednej transakcji: inny proces nie odnotuje złożenia między odczytem a usunięciem.
    with operacja(conn, kontekst), transakcja(conn):
        wiersz = conn.execute(
            "SELECT okres, rodzaj, wycofane_dnia FROM rejestr_vat_nabycie_towarow WHERE id = ?", (nabycie_id,)
        ).fetchone()
        if wiersz is None:
            raise NieprawidloweDaneError(f"Brak nabycia id={nabycie_id}.", kod="rejestr_vat.nabycie_brak")
        okres: str = wiersz[0]
        rodzaj: str = wiersz[1]
        if wiersz[2] is not None:
            raise NieprawidloweDaneError(
                f"Nabycie {nabycie_id} jest wycofane z {wiersz[2]}; wpis ze śladem w dzienniku się nie usuwa.",
                kod="rejestr_vat.wycofane_juz",
            )
        # VAT-UE obejmuje tylko WNT. Import (IMP) do informacji nie wchodzi, więc jego złożenie nie blokuje usunięcia.
        okres_informacji = rv_nabycie.okres_vat_ue(conn, nabycie_id)
        if rodzaj == "WNT" and uslugi_vat_ue.zlozona(conn, okres_informacji):
            raise NieprawidloweDaneError(
                f"Informacja VAT-UE za {okres_informacji} jest już złożona, więc WNT {nabycie_id} nie da się usunąć. Wycofaj je "
                f"z uzasadnieniem (`rejestr-vat nabycie-wycofaj --id {nabycie_id} --uzasadnienie TEKST`, w oknie i na "
                "stronie „Wycofaj nabycie”), a potem złóż korektę.",
                kod="rejestr_vat.nabycie_po_zlozeniu",
            )
        # Ta sama reguła co przy poprawie wiersza po stornie i wycofaniu sprzedaży: JPK_V7M i JPK_V7K
        # (kwartalny niesie wiersz w pliku za ostatni miesiąc kwartału), a także wysyłka bez wyniku.
        if rv_model.jpk_blokuje_wiersz(conn, okres):
            raise NieprawidloweDaneError(
                f"JPK obejmujący {okres} jest już złożony albo wysłany bez wyniku, więc nabycia {nabycie_id} nie da się "
                f"usunąć. Wycofaj je z uzasadnieniem (`rejestr-vat nabycie-wycofaj --id {nabycie_id} --uzasadnienie "
                "TEKST`, w oknie i na stronie „Wycofaj nabycie”), a potem złóż korektę.",
                kod="rejestr_vat.nabycie_po_zlozeniu",
            )
        rv_nabycie.usun_nabycie(conn, nabycie_id=nabycie_id)
        return okres


def _zlozono(conn: sqlite3.Connection, okres: str) -> bool:
    """Czy za własny `okres` złożono VAT-UE albo JPK, albo wysłano JPK bez wyniku.

    Liczy się tylko okres wiersza dowodu. `rv_model.jpk_blokuje_wiersz` bierze też późniejsze pliki (`jpk_zlozony_od`),
    więc zgłaszałby wrzesień po złożeniu tylko października. Docstring `jpk_zlozony_od` każe liczyć późniejszy
    plik tylko przy metodzie kasowej, a kod tego nie sprawdza. Tego nie zmieniam tutaj: ta funkcja zasila też zapis wiersza
    nabycia, a to rozstrzyga prowadzący."""
    return (
        uslugi_vat_ue.zlozona(conn, okres)
        or rv_model.jpk_wysylany_za_okres(conn, okres)
        or rv_model.wysylka_bez_wyniku_za_okres(conn, okres)
    )


def _zdania_korekty_wykazania(
    conn: sqlite3.Connection,
    *,
    przed: tuple[tuple[str, bool], ...],
    faktura_sprzedazy_id: int,
) -> list[str]:
    """Zdania o okresach, których wykazanie dowodu zmieniło się i za które plik jest już złożony albo wysłany bez
    wyniku. Program nie wysyła korekty, więc zdanie mówi, że zmiana dotrze do pliku dopiero korektą składaną ręcznie."""
    po = rv_nabycie.wykazanie_dowodu(conn, faktura_sprzedazy_id=faktura_sprzedazy_id)
    zmienione = sorted({okres for okres, _zerowa in set(przed) ^ set(po)})
    return [
        f"Za {okres} złożono już VAT-UE albo JPK, albo wysłano JPK bez wyniku: zmiana dotrze do pliku dopiero korektą, "
        "którą składa się ręcznie; program jej nie wysyła."
        for okres in zmienione
        if _zlozono(conn, okres)
    ]


def _zlozone_pliki(conn: sqlite3.Connection, *, okres: str, okres_informacji: str, wnt: bool) -> str:
    """Pliki, w których wpis nabycia już jest: JPK za `okres`, który go niesie, i informacja VAT-UE za
    `okres_informacji`, ale tylko dla WNT, bo import do informacji nie wchodzi. Korekta wchodzi do JPK za swój okres
    i do VAT-UE za okres nabycia pierwotnego, więc każdy plik sprawdza się za własny okres. Pusty tekst, gdy żaden
    nie jest złożony."""
    czesci: list[str] = []
    # Ta sama reguła co przy usunięciu i zapisie: wysyłka JPK bez wyniku zmienia plik równie mocno jak przyjęty.
    if rv_model.jpk_blokuje_wiersz(conn, okres):
        czesci.append(f"JPK za {okres}")
    if wnt and uslugi_vat_ue.zlozona(conn, okres_informacji):
        czesci.append(f"informację VAT-UE za {okres_informacji}")
    return " i ".join(czesci)


def wycofaj_nabycie(
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    nabycie_id: int,
    uzasadnienie: str,
) -> str:
    """Wycofuje nabycie zapisane z błędem. Wpis zostaje w bazie z datą i uzasadnieniem, a z rejestru, VAT-UE i JPK
    znika; ten sam numer dokumentu można wpisać od nowa. Działa też po złożeniu okresu: wtedy program mówi, że
    korektę składa się ręcznie, bo nic nie wysyła. Ta sama funkcja dla CLI, okna i strony."""
    with operacja(conn, kontekst):
        okres = rv_nabycie.wycofaj_nabycie(conn, nabycie_id=nabycie_id, uzasadnienie=uzasadnienie)
        rodzaj = conn.execute("SELECT rodzaj FROM rejestr_vat_nabycie_towarow WHERE id = ?", (nabycie_id,)).fetchone()[0]
        zlozone = _zlozone_pliki(
            conn, okres=okres, okres_informacji=rv_nabycie.okres_vat_ue(conn, nabycie_id), wnt=rodzaj == "WNT"
        )
    tekst = f"Wycofano nabycie id={nabycie_id} za {okres}."
    if zlozone:
        tekst += (
            f" Złożone albo wysłane bez wyniku: {zlozone}. Wpis zniknie z tych plików dopiero korektą, "
            "którą składa się ręcznie; program jej nie wysyła."
        )
    return tekst


def wycofaj_dowod(
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    faktura_sprzedazy_id: int,
    uzasadnienie: str,
) -> str:
    """Wycofuje aktywny dowód wywozu faktury z uzasadnieniem i śladem w dzienniku. Faktura wraca do stanu bez
    dowodu: brak pokazuje się do terminu deklaracji, a nowy dowód wpisuje się poleceniem `dowod-wdt`. Złożony plik
    za okres z dowodem albo za okres, do którego dostawa wraca ze stawką krajową, dostaje komunikat o korekcie,
    bo program jej nie wysyła. Ta sama funkcja dla CLI, okna i strony."""
    with operacja(conn, kontekst):
        przed = rv_nabycie.wykazanie_dowodu(conn, faktura_sprzedazy_id=faktura_sprzedazy_id)
        rodzaj = rv_nabycie.wycofaj_dowod(
            conn, faktura_sprzedazy_id=faktura_sprzedazy_id, uzasadnienie=uzasadnienie
        )
        inna = rv_nabycie.faktura_z_dowodem_lancucha(
            conn, faktura_sprzedazy_id=faktura_sprzedazy_id, rodzaj=rodzaj
        )
        # Plik zmienia się tylko za okres, którego wykazanie (okres i 0 %) wycofanie przesunęło. Drugi aktywny dowód
        # w tym samym okresie nic nie przesuwa, więc nie ma czego korygować.
        zdania = _zdania_korekty_wykazania(conn, przed=przed, faktura_sprzedazy_id=faktura_sprzedazy_id)
    tekst = (
        f"Wycofano dowód {rodzaj} faktury id={faktura_sprzedazy_id}. Ta sama dostawa ma jeszcze aktywny dowód na fakturze "
        f"id={inna}, więc dalej liczy się według niego. Jeśli i on jest błędny, wycofaj go osobno."
        if inna is not None
        else
        f"Wycofano dowód {rodzaj} faktury id={faktura_sprzedazy_id}. Bez dowodu dostawa nie wejdzie jako 0 %, "
        "tylko ze stawką krajową (bez stawki program wskaże brak). Brak dowodu program pokazuje tylko do terminu "
        "deklaracji, w której dowód jeszcze daje 0 %; potem już go nie wskazuje."
    )
    for zdanie in zdania:
        tekst += f" {zdanie}"
    return tekst


def zapisz_dowod(
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    faktura_sprzedazy_id: int,
    rodzaj: str,
    data_otrzymania: str,
    dokument: str,
    dzisiaj: date | None = None,
) -> tuple[int, str | None]:
    """Dowód wywozu dla faktury WDT (`rodzaj='WDT'`) albo eksportu (`'EKS'`). Data otrzymania nie może być
    z przyszłości: `dzisiaj` to zegar wstrzykiwany do testów, bez niego wzięta jest dzisiejsza data.

    Zwraca id dowodu i zdanie o złożonych plikach, których zmieni się wykazanie (albo `None`, gdy takich nie ma)."""
    if rodzaj not in ("WDT", "EKS"):
        raise NieprawidloweDaneError(
            f"Rodzaj dowodu {rodzaj!r}: wpisz WDT albo EKS.", kod="rejestr_vat.dowod_dane"
        )
    typ: rv_nabycie.RodzajDowodu = "WDT" if rodzaj == "WDT" else "EKS"
    with operacja(conn, kontekst):
        # Przed pierwszym dowodem wykazanie jest bez dowodu (stawka krajowa), a nie puste: inaczej okres wysyłki z
        # tą stawką wyglądałby jak zmieniony.
        przed = rv_nabycie.wykazanie_dowodu(conn, faktura_sprzedazy_id=faktura_sprzedazy_id) or (
            rv_nabycie.wykazanie_bez_dowodu(conn, faktura_sprzedazy_id=faktura_sprzedazy_id)
        )
        id_dowodu = rv_nabycie.zapisz_dowod(
            conn,
            faktura_sprzedazy_id=faktura_sprzedazy_id,
            rodzaj=typ,
            data_otrzymania=_data("Data otrzymania dowodu", data_otrzymania),
            dokument=dokument,
            dzisiaj=dzisiaj,
        )
        zdania = _zdania_korekty_wykazania(conn, przed=przed, faktura_sprzedazy_id=faktura_sprzedazy_id)
    return id_dowodu, " ".join(zdania) or None


def zapisz_korekte(
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    nabycie_id: int,
    dowod: str,
    data_wystawienia: str,
    kwota: str,
    przyczyna_od_wystawienia: str | None,
    data_przyczyny: str | None,
    potwierdzono_korekte_jpk: bool = False,
    dzisiaj: date | None = None,
) -> rv_nabycie.WynikNabycia:
    """Korekta nabycia z UE (zmniejszenie podstawy). Okres korekty wyznacza dzień przyczyny: `tak` (przyczyna od
    wystawienia nabycia) zostawia ją w okresie nabycia, `nie` wymaga `data_przyczyny`. Kurs i tabelę bierze z nabycia
    pierwotnego, więc korekta ich nie przyjmuje. Ta sama funkcja dla CLI, okna i strony. `dzisiaj` to zegar testu."""
    with operacja(conn, kontekst):
        return rv_nabycie.zapisz_korekte(
            conn,
            nabycie_id=nabycie_id,
            dowod=dowod,
            data_wystawienia=_data("Data wystawienia korekty", data_wystawienia),
            kwota=parsuj_kwote(kwota),
            przyczyna_od_wystawienia=_przyczyna_od_wystawienia(przyczyna_od_wystawienia),
            data_przyczyny=_opcjonalna_data("Data przyczyny", data_przyczyny),
            potwierdzono_korekte_jpk=potwierdzono_korekte_jpk,
            dzisiaj=dzisiaj,
        )


def lista_pozycji_wywozu(conn: sqlite3.Connection, *, faktura_sprzedazy_id: int) -> str:
    """Pozycje `0 WDT` albo `0 EX` faktury z id, nazwą, netto i stanem stawki krajowej. Tylko odczyt; ta sama
    lista w wierszu poleceń, oknie i na stronie, bo stawkę wpisuje się przy konkretnej pozycji."""
    return rv_nabycie.opis_pozycji_wywozu(conn, faktura_sprzedazy_id)


def opis_nabycia_do_potwierdzenia(conn: sqlite3.Connection, *, nabycie_id: int) -> str:
    """Opis nabycia przed skasowaniem, o który okno pyta. Tylko odczyt; odmowy i zapis robi `usun_nabycie`."""
    return rv_nabycie.opis_nabycia_do_potwierdzenia(conn, nabycie_id=nabycie_id)


def opis_dowodu_do_potwierdzenia(conn: sqlite3.Connection, *, faktura_sprzedazy_id: int) -> str:
    """Opis dowodu wywozu przed wycofaniem, o który okno pyta. Tylko odczyt; zapis robi `wycofaj_dowod`."""
    return rv_nabycie.opis_dowodu_do_potwierdzenia(conn, faktura_sprzedazy_id=faktura_sprzedazy_id)


def zapisz_stawke_krajowa(
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    faktura_sprzedazy_id: int,
    cena: str | None,
    stawka_vat: str | None = None,
    stawki_pozycji: str | None = None,
) -> None:
    """Stawka krajowa dla dostawy WDT albo eksportu, osobno dla każdej pozycji `0 WDT` / `0 EX`. `cena`: netto albo brutto.
    Ta sama funkcja dla CLI, okna i strony. Jedno z dwóch: `stawka_vat` (skrót na całą fakturę) albo
    `stawki_pozycji` (tekst `ID=STAWKA`, np. `12=23 13=5`). Program nie zgaduje stawki towaru."""
    tekst_pozycji = (stawki_pozycji or "").strip()
    with operacja(conn, kontekst):
        rv_nabycie.zapisz_stawke_krajowa(
            conn,
            faktura_sprzedazy_id=faktura_sprzedazy_id,
            cena=cena,
            stawka_vat=stawka_vat or None,
            stawki_pozycji=rv_nabycie.parsuj_stawki_pozycji(tekst_pozycji) if tekst_pozycji else None,
        )
