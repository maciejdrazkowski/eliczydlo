"""Zapisy wiersza poleceń, które nie mają adaptera w `klienci/polecenia.py`.

`TYLKO_CLI` to polecenia serwisowe: zapis bez okna i strony jest tu zamierzony,
a powód jest w słowniku. `ZNANE_LUKI` to zapisy, które okno i strona powinny
dostać, ale jeszcze nie mają adaptera. Test `src/tests/test_parytet_cli_zapisy.py`
pilnuje, że każdy zapis bez adaptera ma wpis w jednym z dwóch słowników, że wpis
nie zostaje po powstaniu adaptera i że `ZNANE_LUKI` tylko maleje.
"""

#: Polecenie (podpolecenia po spacji) -> dlaczego nie ma go w oknie ani na stronie.
TYLKO_CLI: dict[str, str] = {
    "jpk przenies-upo": (
        "serwis: przenosi UPO z wysyłki testowej, zapisane przed poprawką nazwy, na "
        "`...-TEST-UPO.xml`; jednorazowa naprawa plików, bezpieczna do ponowienia"
    ),
    "plik ponow": (
        "serwis: ponawia zapis plików, których wpis jest w dzienniku, a plik na dysku "
        "nie powstał (zamknięty w Excelu, brak miejsca); odzyskiwanie po awarii"
    ),
    "podmiot zaloz": (
        "procedura startu nowego podmiotu; wypisuje listę czynności właściciela wobec "
        "urzędów i Harmonogramu, a nie wykonuje ich"
    ),
    "podmiot zarejestruj": (
        "serwis: dopisuje do rejestru podmiot założony przed wprowadzeniem rejestru; "
        "jednorazowe uzupełnienie instalacji"
    ),
    "serwis migruj": (
        "serwis: ręczna migracja bazy przy `migracja_przy_starcie = false`, ze zrzutem "
        "przed migracją; działa na serwerze, nie w oknie"
    ),
    "serwis przepisz-sciezki": (
        "serwis: prefiks ścieżek plików w bazie po przeniesieniu na inną maszynę; bez "
        "`--wykonaj` to tylko próba"
    ),
    "web konto-zaloz": (
        "konto strony zakładane z terminala na serwerze (hasło przez getpass, jednorazowy "
        "link); strona nie ma formularza rejestracji konta"
    ),
    "web konto-odblokuj": (
        "zdjęcie blokady konta strony po złych drugich składnikach; czynność administratora "
        "serwera z terminala"
    ),
    "web konto-resetuj-2fa": (
        "utrata telefonu: reset drugich składników konta strony z terminala; bez ścieżki "
        "przez e-mail"
    ),
    "web konto-zmien-haslo": (
        "zmiana hasła konta strony z terminala (getpass), która unieważnia sesje konta; "
        "czynność administratora serwera"
    ),
    "zdalnie": (
        "wykonawca serwera łącza okna zdalnego (`eliczydlo zdalnie`): odbiera żądania przez "
        "ssh i sam woła adaptery; to proces serwera, nie polecenie z okna"
    ),
}

#: Polecenie zapisu bez adaptera -> czego brakuje w oknie i na stronie.
ZNANE_LUKI: dict[str, str] = {
    "bank eksportuj": "brak eksportu wyciągów do pliku (`uslugi.bank.eksportuj_wyciagi`)",
    "bank import-csv": "brak importu wyciągu CSV (`uslugi.bank.importuj_csv_i_eksportuj`); okno importuje tylko MT940",
    "bank rachunek ustaw-walute": "brak zmiany waluty rachunku (`uslugi.bank.ustaw_walute_rachunku`)",
    "cit profil ustal": "brak ustalenia profilu CIT (`uslugi.cit.ustal_profil`)",
    "cit roczne": "brak eksportu ewidencji rocznej CIT do pliku (`uslugi.cit.eksportuj_ewidencje_roczna`)",
    "cit roznica dodaj": "brak zapisu różnicy CIT (`uslugi.cit.zapisz_roznice`)",
    "cit roznica usun": "brak usunięcia różnicy CIT (`uslugi.cit.usun_roznice`)",
    "faktury cykliczne dodaj": "brak dodania szablonu faktury cyklicznej (`uslugi.kartoteka.dodaj_szablon`)",
    "faktury cykliczne wznow": "brak wznowienia szablonu faktury cyklicznej (`uslugi.kartoteka.wznow_szablon`)",
    "faktury cykliczne zatrzymaj": "brak zatrzymania szablonu faktury cyklicznej (`uslugi.kartoteka.zatrzymaj_szablon`)",
    "kontrahenci dodaj": "brak dodania kontrahenta (`uslugi.kontrahenci.zapisz_kontrahenta`)",
    "kpir eksportuj srodki-trwale": "brak eksportu środków trwałych KPiR do pliku (`uslugi.kpir.eksportuj_srodki_trwale`)",
    "kpir eksportuj zamkniecia": "brak eksportu zamknięć KPiR do pliku (`uslugi.kpir.eksportuj_zamkniecia`)",
    "kpir wydruk": "brak wydruku PDF księgi KPiR (`uslugi.kpir.drukuj_ksiege`)",
    "kpir zaksieguj przychod": "brak zaksięgowania przychodu KPiR z eksportem (`uslugi.kpir.zaksieguj_przychod_i_eksportuj`)",
    "ksef dosylka": "brak dosłania do KSeF faktur sprzedaży z trybu offline (`uslugi.ksef.dosylka_i_eksportuj`)",
    "ksef przypadek": "brak zadeklarowania przypadku offline KSeF (`uslugi.ksef.zadeklaruj_przypadek_offline`)",
    "ksiegi amortyzacja stawka": "brak ustalenia stawki amortyzacji bilansowej (`uslugi.ksiegi.ustal_stawke_amortyzacji_bilansowej`)",
    "ksiegi bilans-otwarcia": "brak wprowadzenia bilansu otwarcia (`uslugi.ksiegi.wprowadz_bilans_otwarcia`)",
    "ksiegi dekret ksieguj": "brak zaksięgowania dekretu (`uslugi.ksiegi.zaksieguj_dekret`)",
    "ksiegi dekret storno": "brak storna dekretu (`uslugi.ksiegi.stornuj_dekret`)",
    "ksiegi konto dodaj": "brak dodania konta do planu kont (`uslugi.ksiegi.dodaj_konto`)",
    "ksiegi konto zamknij": "brak zamknięcia konta w planie kont (`uslugi.ksiegi.zamknij_konto`)",
    "ksiegi konto zasiej": "brak zasiania planu kont (`uslugi.ksiegi.zasiej_plan_kont`)",
    "ksiegi konto znacznik": "brak ustawienia znacznika JPK_KR na koncie (`uslugi.ksiegi.ustaw_znacznik_jpk_kr`)",
    "ksiegi ksiega": "brak eksportu księgi głównej do pliku (`uslugi.ksiegi.eksportuj_ksiege_glowna`)",
    "ksiegi obroty": "brak eksportu zestawienia obrotów i sald do pliku (`uslugi.ksiegi.eksportuj_zestawienie`)",
    "ksiegi okres otworz": "brak otwarcia okresu obrotowego (`uslugi.ksiegi.otworz_okres_obrotowy`)",
    "ksiegi wynik-rozlicz": "brak rozliczenia wyniku finansowego (`uslugi.ksiegi.rozlicz_wynik_finansowy`)",
    "ksiegi zamknij": "brak zamknięcia okresu w księgach (`uslugi.ksiegi.zamknij_okres`)",
    "place pit4r zbuduj": "brak zapisu XML PIT-4R do wskazanego pliku; okno zapisuje tylko do katalogu programu (`place pit4r zapisz`)",
    "place pit8ar zbuduj": "brak zapisu XML PIT-8AR do wskazanego pliku; okno zapisuje tylko do katalogu programu (`place pit8ar zapisz`)",
    "podatki pit36": "brak zapisu wydruku PIT-36 (`uslugi.podatki.zapisz_wydruk_pit36`)",
    "podatki pit36l": "brak zapisu wydruku PIT-36L jako pliku; w oknie jest tylko XML (`podatki pit36l-xml`)",
    "podatki zaliczka": "brak zapisu wydruku deklaracji zaliczkowej (`podatki.deklaracja.generuj_wydruk`) w oknie",
    "pozycje aktywuj": "brak aktywacji pozycji kartoteki (`uslugi.kartoteka.zmien_stan_pozycji`)",
    "pozycje cena": "brak ustawienia ceny pozycji kartoteki (`uslugi.kartoteka.ustaw_cene`)",
    "pozycje dezaktywuj": "brak dezaktywacji pozycji kartoteki (`uslugi.kartoteka.zmien_stan_pozycji`)",
    "pozycje dodaj": "brak dodania pozycji do kartoteki (`uslugi.kartoteka.dodaj_pozycje`)",
    "rejestr-vat eksportuj-sprzedaz": "brak eksportu rejestru sprzedaży VAT do pliku (`uslugi.rejestr_vat.eksportuj_sprzedaz`)",
    "rejestr-vat eksportuj-zakup": "brak eksportu rejestru zakupów VAT do pliku (`uslugi.rejestr_vat.eksportuj_zakup`)",
    "srodki-trwale eksportuj": "brak eksportu środków trwałych do pliku (`uslugi.kpir.eksportuj_srodki_trwale`) pod grupą `srodki-trwale`",
    "umowy dodaj": "brak dodania umowy (`uslugi.umowy.dodaj_umowe`)",
    "umowy zamknij": "brak zamknięcia umowy (`uslugi.umowy.zamknij_umowe`)",
    "wyposazenie dodaj": "brak dodania wyposażenia (`uslugi.wyposazenie.dodaj`)",
    "jpk zamknij-probe": "brak zamknięcia nierozstrzygniętej próby wysyłki JPK jako odrzuconej (`uslugi.jpk.zamknij_probe_odrzucona`)",
}
