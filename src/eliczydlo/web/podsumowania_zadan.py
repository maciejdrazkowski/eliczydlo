"""Czytelne podsumowanie wyniku zadania kolejki dla fragmentu stanu zadania.

Worker zapisuje wynik adaptera jako JSON (`worker.petla._do_json`: pola
dataclassy i jej publiczne właściwości, np. `WynikRachunku.komunikat`).
Okno pokazywało ten sam wynik zdaniami (`QMessageBox`); strona układa je tu
z TYCH SAMYCH pól, bez liczenia i bez własnych reguł: sformułowania, które
domena podaje gotowe (`komunikat`, `ostrzezenia`, `powod`), idą dosłownie.

Rodzaj bez funkcji tutaj nie ma podsumowania — fragment pokazuje wtedy sam
stan i surowy wynik. Każdy ekran dopisuje własne rodzaje do `PODSUMOWANIA`.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import date
from typing import Any

from eliczydlo.ksef.certyfikaty import ETYKIETY_TYPU
from eliczydlo.podatki import rejestr_regul
from eliczydlo.web.formaty import tekst

#: Wynik zadania bywa słownikiem (większość rodzajów) albo listą (`ksef_dosylka`: partia pozycji).
Podsumowanie = Callable[[Any], list[str]]


def _lista(wartosc: Any) -> list[Any]:
    return wartosc if isinstance(wartosc, list) else []


def _kontrahent_sprawdz(wynik: dict[str, Any]) -> list[str]:
    nip = tekst(wynik.get("nip"))
    if wynik.get("blad"):
        # Stan „usługa MF niedostępna”: program nie wie NIC o tym NIP-ie, więc
        # nie wolno napisać „nieznaleziony” (to byłoby twierdzenie bez odpowiedzi).
        linie = [f"NIP {nip}: NIE SPRAWDZONO — biała lista VAT jest niedostępna."]
    elif wynik.get("znaleziony"):
        linie = [
            f"NIP {nip}: {tekst(wynik.get('nazwa'))} — status VAT: {tekst(wynik.get('status_vat'))} "
            f"(sprawdzono {tekst(wynik.get('data_sprawdzenia'))})"
        ]
    else:
        linie = [f"NIP {nip}: NIEZNALEZIONY na białej liście VAT."]
    linie += [f"OSTRZEŻENIE: {o}" for o in _lista(wynik.get("ostrzezenia"))]
    return linie


def _rachunek_dostawcy_sprawdz(wynik: dict[str, Any]) -> list[str]:
    # `komunikat` niesie instrukcję ZAW-NR i identyfikator zapytania — jedyny
    # dowód sprawdzenia za rok; idzie w całości, tak jak w oknie.
    return [tekst(wynik.get("komunikat"))]


def _kontrahent_gus_sprawdz(wynik: dict[str, Any]) -> list[str]:
    nip = tekst(wynik.get("nip"))
    if wynik.get("blad"):
        # Brak odpowiedzi nie jest „nieznaleziony": rejestr nie odpowiedział,
        # więc program nie wie o tym NIP-ie nic.
        linie = [f"NIP {nip}: NIE SPRAWDZONO — rejestr REGON (GUS) nie odpowiedział."]
    elif not wynik.get("znaleziony"):
        linie = [f"NIP {nip}: NIEZNALEZIONY w rejestrze REGON (GUS)."]
    else:
        linie = [
            f"NIP {nip}: {tekst(wynik.get('nazwa'))}",
            f"REGON: {tekst(wynik.get('regon'))}",
            f"Adres: {tekst(wynik.get('adres'))}",
        ]
    if wynik.get("zakonczona_dnia"):
        linie.append(
            f"DZIAŁALNOŚĆ ZAKOŃCZONA {tekst(wynik.get('zakonczona_dnia'))}: nic nie zapisano do cache kontrahentów."
        )
    # Dane testowe nie trafiają do cache; użytkownik ma to przeczytać, nie domyślać się.
    if wynik.get("srodowisko") == "test":
        linie.append("DANE TESTOWE GUS: nic nie zapisano do cache kontrahentów.")
    return linie


def _kontrahent_vies_sprawdz(wynik: dict[str, Any]) -> list[str]:
    # `komunikat` (WynikVies) niesie w całości stan (także odmowę i awarię)
    # plus dowód sprawdzenia; nazwa i adres idą osobno, bo komunikat ich nie
    # wymienia.
    linie = [tekst(wynik.get("komunikat"))]
    if wynik.get("nazwa"):
        linie.append(f"Nazwa: {tekst(wynik.get('nazwa'))}")
    if wynik.get("adres"):
        linie.append(f"Adres: {tekst(wynik.get('adres'))}")
    return linie


def _ksef_pull(wynik: dict[str, Any]) -> list[str]:
    linie = [f"Środowisko: {tekst(wynik.get('srodowisko'))}. Okno: {tekst(wynik.get('okno_od'))} → {tekst(wynik.get('okno_do'))}"]
    nowe, kwarantanna = _lista(wynik.get("nowe")), _lista(wynik.get("kwarantanna"))
    if wynik.get("bez_zmian"):
        linie.append("Brak nowych faktur od ostatniego uruchomienia.")
    else:
        linie.append(f"Nowe faktury: {len(nowe)}. Kwarantanna (błąd XSD): {len(kwarantanna)}.")
    linie.append(f"Pominięte (już znane): {tekst(wynik.get('juz_znane_pominiete'))}.")
    konflikty = _lista(wynik.get("konflikty_rejestru"))
    linie.append(f"Konflikt z rejestrem dokumentów (nie wstawiono): {len(konflikty)}.")
    nieznany_rodzaj = _lista(wynik.get("nieznany_rodzaj"))
    linie.append(f"Nieznany rodzaj faktury (nie wstawiono): {len(nieznany_rodzaj)}.")
    skrot_niezgodny, naprawione = _lista(wynik.get("skrot_niezgodny")), _lista(wynik.get("naprawione"))
    linie.append(f"Skrót nie zgadza się z KSeF (bez zmian w bazie, osobno od XSD): {len(skrot_niezgodny)}.")
    linie.append(f"Naprawione (zgodny skrót z KSeF): {len(naprawione)}.")
    linie += [f"NOWA {numer}" for numer in nowe]
    linie += [f"KWARANTANNA {numer}" for numer in kwarantanna]
    linie += [f"KONFLIKT {opis}" for opis in konflikty]
    linie += [f"NIEZNANY RODZAJ {opis}" for opis in nieznany_rodzaj]
    linie += [f"NAPRAWIONA {numer}" for numer in naprawione]
    linie += [f"SKRÓT {opis}" for opis in skrot_niezgodny]
    linie += [f"NAPRAWA BŁĄD {opis}" for opis in _lista(wynik.get("naprawa_bledy"))]
    linie += [f"OSTRZEŻENIE (sekrety): {o}" for o in _lista(wynik.get("ostrzezenia_bezpieczenstwa"))]
    return linie


def _ksef_zbiorcze(wynik: dict[str, Any]) -> list[str]:
    linie = [f"Sprawdzono identyfikatory zbiorcze: {tekst(wynik.get('sprawdzone'))}"]
    linie += [f"OSTRZEŻENIE (identyfikatory zbiorcze): {o}" for o in _lista(wynik.get("bledy"))]
    return linie


def _akapit_wizualizacji(wynik: dict[str, Any]) -> list[str]:
    wizualizacja = wynik.get("wizualizacja") or {}
    if wizualizacja.get("zapisano"):
        return [f"PDF odświeżony numerem KSeF: {tekst(wizualizacja.get('sciezka'))}"]
    if wizualizacja.get("powod_odmowy"):
        # Odmowa odświeżenia musi być widoczna: ten plik idzie do kontrahenta.
        return [f"UWAGA — PDF NIE ZOSTAŁ ODŚWIEŻONY: {tekst(wizualizacja.get('powod_odmowy'))}"]
    return []


#: Zdanie jak w CLI (`__main__._wypisz_kolumne3`, `faktury niezaksiegowane`).
_DOKONCZ_KSIEGOWANIE = (
    "UWAGA: brak wpisu KPiR albo dekretu dla tej faktury, kolumna 3 NIE uzupełniona. Dokończ "
    "księgowanie: `faktury niezaksiegowane`, potem `faktury dokoncz-ksiegowanie` "
    "(JDG: wpis KPiR, spółka: dekret, z --termin)."
)


def _ksef_zamknij_szkic(wynik: dict[str, Any]) -> list[str]:
    """Zamknięty szkic: faktura odrzucona z powodem, a zdanie o zastępstwie z usługi (ta sama treść co w CLI i oknie)."""
    r = wynik.get("rozstrzygniecie") or {}
    numer = tekst(r.get("numer"))
    return [
        f"Szkic {numer} zamknięty jako odrzucony z powodem. Faktura nie jest w obrocie.",
        tekst(wynik.get("zamiast")),
        "Dowód: wpis faktura_szkic_zamkniety w dzienniku zdarzeń.",
    ]


def _ksef_rozstrzygnij_probe(wynik: dict[str, Any]) -> list[str]:
    r = wynik.get("rozstrzygniecie") or {}
    numer, powod = tekst(r.get("numer")), tekst(r.get("powod"))
    linie = [f"OSTRZEŻENIE o sekretach: {o}" for o in _lista(r.get("ostrzezenia_bezpieczenstwa"))]
    if r.get("wynik") == "doszla":
        linie += [
            f"Faktura {numer} JEST w KSeF — numer {tekst(r.get('nr_ksef'))}. {powod}",
            "Próba zamknięta, faktura oznaczona jako przyjęta.",
            *_akapit_wizualizacji(wynik),
        ]
        # Numer KSeF wpisuje się do księgi tylko przy istniejącym wpisie. Bez tej linii strona
        # pokazywała „przyjęta”, a przychodu w KPiR nie było, jak CLI ostrzega.
        if _brak_w_ksiegach(wynik.get("kpir") or {}):
            linie.append(_DOKONCZ_KSIEGOWANIE)
        # Błąd kolumny 3 albo eksportu po rozstrzygnięciu idzie na stronę jak w CLI, a nie znika w JSON.
        kpir = wynik.get("kpir") or {}
        if kpir.get("blad"):
            linie.append(
                f"NIE DOMKNIĘTO księgowania faktury {numer}: kolumna 3 KPiR NIE uzupełniona: "
                f"{tekst(kpir.get('blad'))}. Ponowi się przy następnym biegu dosyłki."
            )
        elif kpir.get("blad_eksportu"):
            linie.append(f"NIE DOMKNIĘTO eksportu KPiR faktury {numer}: {tekst(kpir.get('blad_eksportu'))}")
    elif r.get("wynik") == "nie_doszla":
        linie += [
            f"Faktury {numer} NIE MA w KSeF. {powod}",
            "Próba zamknięta — fakturę można wysłać ponownie.",
        ]
    elif r.get("usluga_nieosiagalna"):
        linie += [
            f"KSeF nie odpowiada — nie udało się zapytać o stan faktury {numer}. Nic NIE zostało "
            "zmienione: próba nadal jest otwarta, a faktura nadal zablokowana. Spróbuj ponownie, gdy "
            "wróci połączenie, albo sprawdź fakturę w aplikacji KSeF i zapisz jej stan ręcznie "
            "(działa bez sieci).",
            f"Szczegóły: {powod}",
        ]
    else:
        linie += [
            f"NIE ROZSTRZYGNIĘTO stanu faktury {numer}. {powod}",
            "Nic nie zostało zmienione: próba nadal jest otwarta, a faktura nadal zablokowana. "
            "Spróbuj ponownie za chwilę albo sprawdź fakturę w aplikacji KSeF i zapisz jej stan ręcznie.",
        ]
    return linie


def _numer_ksef_wystawienia(w: dict[str, Any]) -> str:
    """Numer KSeF albo powód, dla którego go nie ma.

    Online w statusie `wyslana` ma numer dopiero, gdy KSeF odpowie na sesję, więc brak numeru nie
    znaczy tu trybu offline: użytkownik uznałby fakturę za niewysłaną i wystawił ją drugi raz."""
    if w.get("nr_ksef"):
        return tekst(w.get("nr_ksef"))
    if w.get("tryb_wystawienia") == "online" and w.get("status") == "wyslana":
        return "(brak — wysłana, numeru jeszcze brak, nie wysyłaj ponownie)"
    if w.get("tryb_wystawienia") == "offline":
        return "(brak — tryb offline)"
    return "(brak)"


def _brak_w_ksiegach(flagi: dict[str, Any]) -> bool:
    """JDG: brak wpisu KPiR; spółka: brak dekretu. CLI (`__main__._wypisz_kolumne3`) i okno
    (`uslugi.ksef.opis_ksiegi_po_doszlej`) ostrzegają o obu, więc strona też."""
    return flagi.get("brak_wpisu_kpir") is True or flagi.get("brak_dekretu") is True


def _faktura_wystaw(wynik: dict[str, Any]) -> list[str]:
    w = wynik.get("wystawienie") or {}
    linie = [
        f"Faktura {tekst(w.get('numer'))}: status {tekst(w.get('status'))}, "
        f"numer KSeF: {_numer_ksef_wystawienia(w)}."
    ]
    linie += [f"Biała lista: {o}" for o in _lista(w.get("ostrzezenia_bialej_listy"))]
    linie += [f"Limit zwolnienia z VAT: {o}" for o in _lista(w.get("ostrzezenia_limitu_vat"))]
    linie += [f"OSTRZEŻENIE (sekrety): {o}" for o in _lista(w.get("ostrzezenia_bezpieczenstwa"))]
    linie += [f"UWAGA VAT UE: {o}" for o in _lista(w.get("ostrzezenia_vat_ue"))]
    linie += [f"OSTRZEŻENIE (termin wystawienia): {o}" for o in _lista(w.get("ostrzezenia_terminu"))]
    if wynik.get("odmowa_kpir"):
        linie.append(f"ODMOWA KPiR (faktura w KSeF, rejestr VAT zapisany): {wynik['odmowa_kpir']}")
    if wynik.get("nie_dokonczono"):
        linie.append(f"NIE DOKOŃCZONO po wysyłce do KSeF: {wynik['nie_dokonczono']}")
    if w.get("ostrzezenie_pliku_upo"):
        linie.append(f"OSTRZEŻENIE (plik UPO, wystawienie zostaje): {w['ostrzezenie_pliku_upo']}")
    if wynik.get("ostrzezenie_zapisu"):
        linie.append(f"OSTRZEŻENIE (termin zapisu KPiR): {wynik['ostrzezenie_zapisu']}")
    if wynik.get("kpir_wpis_id") is not None:
        linie.append(f"Zaksięgowano jako kpir_wpis id={tekst(wynik.get('kpir_wpis_id'))}.")
    if wynik.get("dekret_id") is not None:
        linie.append(f"Zadekretowano: dekret {tekst(wynik.get('dekret_id'))}.")
    if wynik.get("rejestr_vat_id") is not None:
        linie.append(f"Zasilono rejestr VAT: id={tekst(wynik.get('rejestr_vat_id'))}.")
    return linie


def _ksef_wniosek_certyfikat(wynik: dict[str, Any]) -> list[str]:
    linie = [
        f"Certyfikat wystawiony: {tekst(wynik.get('nazwa'))}",
        f"Typ: {ETYKIETY_TYPU.get(tekst(wynik.get('typ')), tekst(wynik.get('typ')))}",
        f"Plik: {tekst(wynik.get('sciezka_p12'))}",
        f"Numer seryjny: {tekst(wynik.get('numer_seryjny'))}, wniosek: {tekst(wynik.get('numer_referencyjny'))}",
    ]
    wazne_do = tekst(wynik.get("wazne_do"))
    if wazne_do:
        linie.append(f"Ważny do: {wazne_do}")
    for ostrzezenie in _lista(wynik.get("ostrzezenia")):
        linie.append(f"OSTRZEŻENIE: {tekst(ostrzezenie)}")
    return linie


#: Zdanie stałe pod każdym wynikiem bramki testowej e-Deklaracji: UPO testowe
#: wygląda jak prawdziwe, a złożeniem nie jest.
NIE_JEST_ZLOZENIEM = (
    "ŚRODOWISKO TESTOWE: to NIE jest złożenie zeznania w urzędzie i nie ma wpisu w rejestrze złożeń."
)


def _edeklaracje_status_test(wynik: dict[str, Any]) -> list[str]:
    ref = tekst(wynik.get("ref_id"))
    kod = f"{tekst(wynik.get('status'))} — {tekst(wynik.get('status_opis'))}"
    stan = wynik.get("stan")
    if stan == "przyjete":
        linie = [f"Bramka testowa przyjęła dokument (numer referencyjny {ref}).", f"UPO testowe zapisane: {tekst(wynik.get('sciezka_upo'))}"]
    elif stan == "blad_zapisu_upo":
        linie = [
            f"Bramka testowa przyjęła dokument (numer referencyjny {ref}), ale pliku UPO nie zapisano: {tekst(wynik.get('blad_zapisu_upo'))}.",
            "Pobierz UPO ponownie poleceniem `edeklaracje status` z wiersza poleceń.",
        ]
    elif stan == "odrzucone":
        linie = [f"Bramka testowa ODRZUCIŁA dokument: kod {kod}.", f"Numer referencyjny: {ref}."]
    elif stan == "blad_zadania":
        linie = [
            f"Bramka zgłosiła błąd komunikatu albo serwera (kod {kod}); to nie jest odrzucenie dokumentu.",
            f"Numer referencyjny: {ref}. Sprawdź status ponownie za chwilę.",
        ]
    elif stan == "upo_niedostepne":
        linie = [
            f"Przetwarzanie zakończone, ale UPO jeszcze niedostępne: kod {kod}.",
            f"Numer referencyjny: {ref}. Sprawdź status później.",
        ]
    elif stan == "w_trakcie":
        linie = [
            f"Dokument jest jeszcze przetwarzany: kod {kod}.",
            f"Numer referencyjny: {ref}. Sprawdź status ponownie za chwilę.",
        ]
    else:
        linie = [
            f"Bramka zwróciła status {kod}, którego program nie obsługuje.",
            f"Numer referencyjny: {ref}. Sprawdź status ponownie za chwilę.",
        ]
    return [*linie, NIE_JEST_ZLOZENIEM]


def _faktura_kurs_uzupelnij(wynik: dict[str, Any]) -> list[str]:
    if wynik.get("zrodlo") == "zapisany":
        linie = [
            f"Faktura {tekst(wynik.get('numer_faktury'))}: kurs PIT był już zapisany "
            f"({tekst(wynik.get('kurs'))}, tabela {tekst(wynik.get('tabela'))})."
        ]
    else:
        zrodlo = (
            f"z NBP, tabela {tekst(wynik.get('tabela'))} z dnia {tekst(wynik.get('data_publikacji'))}"
            if wynik.get("zrodlo") == "nbp"
            else f"wpisany ręcznie, tabela {tekst(wynik.get('tabela'))}"
        )
        linie = [
            f"Uzupełniono kurs faktury {tekst(wynik.get('numer_faktury'))}: {tekst(wynik.get('kurs'))} ({zrodlo})."
        ]
    linie.append(f"Netto w złotych dla KPiR: {tekst(wynik.get('netto_pln'))} zł.")
    if wynik.get("kurs_vat") is not None:
        linie.append(
            f"Kurs VAT (art. 31a ustawy o VAT): {tekst(wynik.get('kurs_vat'))} "
            f"(z NBP, tabela {tekst(wynik.get('tabela_vat'))} z dnia {tekst(wynik.get('data_publikacji_vat'))})."
        )
    return linie


def _bank_rozstrzygnij(wynik: dict[str, Any]) -> list[str]:
    linie = ["Pozycja wyciągu rozstrzygnięta: przypisanie zapisane."]
    if wynik.get("uwagi"):
        linie.append(tekst(wynik.get("uwagi")))
    linie.extend(f"OSTRZEŻENIE: {tekst(o)}" for o in wynik.get("ostrzezenia") or [])
    return linie


def _bank_roznica_uzupelnij(wynik: dict[str, Any]) -> list[str]:
    linie = ["Różnica kursowa zaksięgowana, KPiR przeliczony."]
    linie.extend(f"OSTRZEŻENIE: {tekst(o)}" for o in wynik.get("ostrzezenia") or [])
    return linie


def _faktura_sprzedazy_kurs_uzupelnij(wynik: dict[str, Any]) -> list[str]:
    return [
        f"Uzupełniono kurs KPiR faktury sprzedaży {tekst(wynik.get('numer_faktury'))}: {tekst(wynik.get('kurs'))} "
        f"(z NBP, tabela {tekst(wynik.get('tabela'))} z dnia {tekst(wynik.get('data_publikacji'))}).",
        f"Netto w złotych dla KPiR: {tekst(wynik.get('netto_pln_kpir'))} zł.",
        "Wpis do KPiR dopisuje „Dokończ księgowanie” w szczegółach faktury.",
    ]


def _faktura_zakup_zadekretuj(wynik: dict[str, Any]) -> list[str]:
    linie = [f"Zadekretowano: dekret {tekst(wynik.get('dekret_id'))}."]
    kurs = wynik.get("kurs")
    if kurs is not None:
        # Ten sam zapis co CLI: waluta, kurs z przecinkiem, tabela, dzień kursu i skąd jest kurs.
        zrodlo = "z faktury" if kurs.get("zrodlo") == "faktura" else "z NBP dla dnia operacji"
        linie.append(
            f"Kurs {tekst(kurs.get('waluta'))} {tekst(kurs.get('kurs')).replace('.', ',')} "
            f"(tabela {tekst(kurs.get('tabela'))}, dzień kursu {tekst(kurs.get('data_kursu'))}, {zrodlo})."
        )
    # Dekretacja zakupu zawsze zasila rejestr VAT: odmowa sprzedawcy testowego wraca wcześniej, jako odmowa.
    linie.append(f"Zasilono rejestr VAT (zakup): id={tekst(wynik.get('rejestr_vat_id'))}.")
    # Zdanie o okresie VAT, gdy okres jest już w złożonym JPK. Dekret przeszedł, więc to jest ostrzeżenie, a nie odmowa.
    if wynik.get("informacja"):
        linie.append(f"OSTRZEŻENIE: {tekst(wynik.get('informacja'))}")
    return linie


def _maly_podatnik_kurs(wynik: dict[str, Any]) -> list[str]:
    return [
        f"Potwierdzono kurs euro na {tekst(wynik.get('rok'))} r.: {tekst(wynik.get('kurs'))} zł "
        f"(tabela {tekst(wynik.get('tabela'))}, z dnia {tekst(wynik.get('data_publikacji'))}, "
        f"dzień kursu {tekst(wynik.get('dzien_kursu'))}).",
    ]


def _kurs_nbp_pobierz(wynik: dict[str, Any]) -> list[str]:
    if wynik.get("blad"):
        # Ten sam trójstan co w oknie: awaria sieci nie jest odpowiedzią „nie ma kursu”.
        return [f"NIE POBRANO kursu {tekst(wynik.get('waluta'))} na dzień {tekst(wynik.get('na_dzien'))}: {tekst(wynik.get('blad'))}"]
    return [
        f"Kurs {tekst(wynik.get('waluta'))} do przepisania: {tekst(wynik.get('kurs_do_wpisania'))} "
        f"(tabela {tekst(wynik.get('tabela'))}, z dnia {tekst(wynik.get('data_publikacji'))}) — "
        f"dla zdarzenia z dnia {tekst(wynik.get('na_dzien'))}.",
        "Przepisz tę wartość do pól „Kurs NBP” i „Numer tabeli NBP” formularza i zapisz je "
        "zwykłą drogą — program sam niczego nie wpisuje.",
    ]


def _wycena_zobowiazan_walutowych(wynik: dict[str, Any]) -> list[str]:
    wyceny = _lista(wynik.get("wyceny"))
    linie = [
        f"Wycena zobowiązań na dzień bilansowy {tekst(wynik.get('dzien'))}: wycenionych pozycji {len(wyceny)}."
    ]
    for w in wyceny:
        linie.append(
            f"Wycena {tekst(w.get('id'))} (rozrachunek {tekst(w.get('rozrachunek_id'))}): "
            f"{tekst(w.get('kwota_waluty'))} {tekst(w.get('waluta'))} x kurs {tekst(w.get('kurs'))} "
            f"(tabela {tekst(w.get('tabela_nbp'))}, z dnia {tekst(w.get('data_kursu'))}) = "
            f"{tekst(w.get('wartosc_bilansowa'))} zł, w księdze {tekst(w.get('wartosc_ksiegi'))} zł; "
            f"{tekst(w.get('kierunek_roznicy'))} {tekst(w.get('kwota_roznicy'))} zł, "
            f"odwrócenie z dnia {tekst(w.get('odwrocenie_dzien'))}."
        )
    for rozrachunek_id in _lista(wynik.get("juz_wycenione")):
        linie.append(f"Pominięto rozrachunek {tekst(rozrachunek_id)}: już wyceniony.")
    return linie


def _tak_nie(wartosc: object) -> str:
    return "tak" if wartosc is True else "nie" if wartosc is False else "—"


def _cit_kurs_art38ae(wynik: dict[str, Any]) -> list[str]:
    return [
        f"Zapisano kurs NBP {wynik.get('kurs')} z dnia {wynik.get('dzien_kursu')} "
        f"(tabela {wynik.get('tabela')}) do progu art. 38ae."
    ]


def _cit_stawka_potwierdz(wynik: dict[str, Any]) -> list[str]:
    # Stawka z rejestru na dzień kursu, czyli dzień, którego dotyczy potwierdzenie; brak kursu to dzisiaj.
    dzien = date.fromisoformat(str(wynik["dzien_kursu"])) if wynik.get("dzien_kursu") else date.today()
    stawka = rejestr_regul.procent_tekst(rejestr_regul.CIT_STAWKA_OBNIZONA, dzien)
    return [
        f"Potwierdzono warunki stawki {stawka}%: wyłączenie z ust. 1a "
        f"{_tak_nie(wynik.get('ust_1a'))}, z ust. 1c "
        f"{_tak_nie(wynik.get('ust_1c'))}, zyski kapitałowe "
        f"{_tak_nie(wynik.get('zyski_kapitalowe'))}.",
        f"Kurs EUR z dnia {tekst(wynik.get('dzien_kursu'))}: {tekst(wynik.get('kurs'))} "
        f"(tabela {tekst(wynik.get('tabela'))}, publikacja {tekst(wynik.get('data_publikacji'))}).",
    ]


def _aktualizacja_sprawdz(wynik: dict[str, Any]) -> list[str]:
    najnowsza = tekst(wynik.get("najnowsza"))
    lokalna = tekst(wynik.get("lokalna"))
    if wynik.get("blad"):
        return [f"Nie udało się sprawdzić: {tekst(wynik.get('blad'))}"]
    if wynik.get("jest_nowa"):
        return [
            f"Dostępna nowa wersja: {najnowsza} (bieżąca: {lokalna}).",
            f"Adres wydania: {tekst(wynik.get('adres'))}.",
            "Zanim zainstalujesz, zrób kopię bazy: `aktualizacja kopia "
            f"--wersja {najnowsza}` (albo przycisk na ekranie Backup).",
        ]
    return [f"Program jest aktualny (wersja {lokalna})."]


def _ksef_dosylka(wynik: Any) -> list[str]:
    """Partia dosyłki: faktury pominięte z powodem (tak jak CLI: `POMINIĘTO fakturę`), reszta po statusie.

    Pominięta faktura nie idzie do KSeF i zostaje offline. Bez tej linii strona pokazywała samo "wykonane"
    i powód z polem JSON, a poprawka środowiska była niewidoczna."""
    linie: list[str] = []
    for pozycja in _lista(wynik):
        if not isinstance(pozycja, dict):
            continue
        d = pozycja.get("dosylka") or {}
        numer = tekst(d.get("numer"))
        if d.get("status") == "pominieta":
            linie.append(
                f"POMINIĘTO fakturę {numer} (id={tekst(d.get('faktura_id'))}): {tekst(d.get('powod_pominiecia'))}"
            )
        elif d.get("status") == "odrzucona":
            linie.append(f"Faktura {numer}: odrzucona przez KSeF: {tekst(d.get('powod_odrzucenia'))}")
            if d.get("storno_nieudane"):
                linie.append(f"Faktura {numer}: NIE UDAŁO SIĘ zdjąć ujęcia: {tekst(d.get('storno_nieudane'))}")
            elif pozycja.get("nadrobienie"):
                linie.append(f"Faktura {numer}: zdjęto zaległe ujęcie.")
            if pozycja.get("polecenie_zastepcze"):
                linie.append(
                    f"Faktura {numer}: wystaw fakturę zastępczą poleceniem: {tekst(pozycja.get('polecenie_zastepcze'))}."
                )
        else:
            linie.append(
                f"Faktura {numer}: status {tekst(d.get('status'))}, "
                f"numer KSeF: {tekst(d.get('nr_ksef')) or '(brak)'}."
            )
        # Dosyłka domyka księgę po każdej fakturze; błąd albo brak wpisu KPiR zostają w wyniku,
        # więc strona musi je podać tak samo jak CLI, a nie chować w surowym JSON.
        if pozycja.get("blad_domkniecia"):
            linie.append(
                f"NIE DOMKNIĘTO księgowania faktury {numer}: {tekst(pozycja.get('blad_domkniecia'))}. "
                "Ponowi się przy następnym biegu dosyłki."
            )
        elif pozycja.get("blad_eksportu"):
            # Kolumna 3 jest zapisana, więc dosyłka jej nie ponowi; eksport odtwarza `faktury dokoncz-ksiegowanie`.
            linie.append(f"NIE DOMKNIĘTO eksportu KPiR faktury {numer}: {tekst(pozycja.get('blad_eksportu'))}")
        elif _brak_w_ksiegach(pozycja):
            linie.append(_DOKONCZ_KSIEGOWANIE)
        odmowa_pdf = (pozycja.get("wizualizacja") or {}).get("powod_odmowy")
        if odmowa_pdf:
            linie.append(f"PDF faktury {numer} NIE ZOSTAŁ ODŚWIEŻONY: {tekst(odmowa_pdf)}")
        linie += [f"OSTRZEŻENIE (sekrety): {o}" for o in _lista(d.get("ostrzezenia_bezpieczenstwa"))]
    return linie


def _ksef_ponow_wysylke(wynik: Any) -> list[str]:
    """Ponowiona wysyłka szkicu: ta sama treść, numer KSeF i status, jak w CLI `faktury ponow-wysylke`."""
    if not isinstance(wynik, dict):
        return []
    linie = [
        f"Faktura {tekst(wynik.get('numer'))}: wysłano zapisaną treść bez zmian do środowiska "
        f"{tekst(wynik.get('srodowisko'))}, status {tekst(wynik.get('status'))}, numer KSeF: "
        f"{tekst(wynik.get('nr_ksef')) or '(brak)'}.",
        f"Księgowanie domknij: `faktury dokoncz-ksiegowanie --faktura {tekst(wynik.get('faktura_id'))}` "
        "(JDG: wpis KPiR; spółka: dekret, dopisz `--termin RRRR-MM-DD`).",
    ]
    if wynik.get("ostrzezenie_pliku_upo"):
        linie.append(f"UWAGA: UPO nie zapisano do pliku: {tekst(wynik.get('ostrzezenie_pliku_upo'))}")
    linie += [f"OSTRZEŻENIE (sekrety): {o}" for o in _lista(wynik.get("ostrzezenia_bezpieczenstwa"))]
    plan = wynik.get("plan_do_wznowienia")
    if plan is not None:
        linie.append(
            f"Plan cykliczny nr {plan} stoi w „wystawiana”: domknij go poleceniem "
            f"`python -m eliczydlo faktury plan wznow --id {plan}` (bez wysyłki)."
        )
    return linie


PODSUMOWANIA: dict[str, Podsumowanie] = {
    "edeklaracje_status_test": _edeklaracje_status_test,
    "edeklaracje_wyslij_test_z_konfiguracji": _edeklaracje_status_test,
    "kurs_nbp_pobierz": _kurs_nbp_pobierz,
    "wycena_zobowiazan_walutowych": _wycena_zobowiazan_walutowych,
    "faktura_kurs_uzupelnij": _faktura_kurs_uzupelnij,
    "faktura_sprzedazy_kurs_uzupelnij": _faktura_sprzedazy_kurs_uzupelnij,
    "bank_rozstrzygnij": _bank_rozstrzygnij,
    "bank_roznica_uzupelnij": _bank_roznica_uzupelnij,
    "faktura_zakup_zadekretuj": _faktura_zakup_zadekretuj,
    "maly_podatnik_kurs": _maly_podatnik_kurs,
    "cit_stawka_potwierdz": _cit_stawka_potwierdz,
    "cit_kurs_art38ae": _cit_kurs_art38ae,
    "kontrahent_sprawdz": _kontrahent_sprawdz,
    "kontrahent_gus_sprawdz": _kontrahent_gus_sprawdz,
    "kontrahent_vies_sprawdz": _kontrahent_vies_sprawdz,
    "rachunek_dostawcy_sprawdz": _rachunek_dostawcy_sprawdz,
    "ksef_dosylka": _ksef_dosylka,
    "ksef_ponow_wysylke": _ksef_ponow_wysylke,
    "ksef_pull": _ksef_pull,
    "ksef_zbiorcze": _ksef_zbiorcze,
    "ksef_rozstrzygnij_probe": _ksef_rozstrzygnij_probe,
    "ksef_zamknij_szkic": _ksef_zamknij_szkic,
    "ksef_wniosek_certyfikat": _ksef_wniosek_certyfikat,
    "faktura_wystaw": _faktura_wystaw,
    "faktura_zaliczkowa": _faktura_wystaw,
    "faktura_korekta": _faktura_wystaw,
    "faktura_wystaw_z_planu": _faktura_wystaw,
    "aktualizacja_sprawdz": _aktualizacja_sprawdz,
}


def podsumuj(rodzaj: str, wynik: dict[str, Any] | None) -> list[str]:
    """Zdania do pokazania pod stanem zadania. Pusta lista: brak funkcji dla
    rodzaju, zadanie jeszcze trwa albo zakończyło się błędem (wtedy fragment
    pokazuje `blad`)."""
    funkcja = PODSUMOWANIA.get(rodzaj)
    if funkcja is None or not isinstance(wynik, dict) or "wynik" not in wynik:
        return []
    zawartosc = wynik["wynik"]
    return funkcja(zawartosc) if isinstance(zawartosc, (dict, list)) else []
