"""Ekran „Centrum systemu > Backup".

`uslugi.backup` jest bramą kompletną — ten moduł
tylko woła ją przez wątek roboczy (`gui.polecenia`: wątek
interfejsu nigdy nie dotyka bazy) i renderuje wynik.

## Co ten ekran świadomie NIE pokazuje

Nie ma tu kafli `Integralność`, `Ostatnie pełne odtworzenie` ani
`RPO / RTO`, bo program nie ma jak ich uczciwie
wypełnić: dwa pierwsze wymagałyby
historii kopii (BRAK NA POZIOMIE SCHEMATU — `historia_kopii` nie
istnieje), a `RPO / RTO` to pojęcie z usługi chmurowej, którego program
nie ma w ogóle. Ekran pokazuje wyłącznie to, co `uslugi.backup.StanKopii`
naprawdę wie: listę zrzutów lokalnych, gotowość wysyłki i datę
OSTATNIEGO UDANEGO testu odtworzenia (jeśli był).

Zrzut lokalny jest NIESZYFROWANY — ekran mówi to wprost, zamiast
sugerować szyfrowanie."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from PySide6.QtWidgets import (

    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QStackedWidget,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from eliczydlo.bledy import BackupError
from eliczydlo.core.backup import katalog_zrzutow_lokalny
from eliczydlo.core.config import Konfiguracja
from eliczydlo.gui import polecenia, styl
from eliczydlo.gui.bez_polaczenia import BannerBezPolaczenia
from eliczydlo.gui.dialogi import PowlokaEkranu, pokaz_blad_domenowy, potwierdz_nieodwracalne
from eliczydlo.gui.model_backup import ModelZrzutyBackup
from eliczydlo.gui.powloka import (

    Karta,
    NakladkaZajetosci,
    PustyStan,
    STAN_INFORMACJA,
    naglowek_ekranu,
    zastosuj_wyglad_tabeli,
)
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.uslugi.backup import StanKopii, WynikProbnegoOdtworzenia, ZrzutLokalny

_POL_STAN = "centrum_backup_stan"
_POL_KOPIA = "centrum_backup_kopia"
_POL_INTEGRALNOSC = "centrum_backup_integralnosc"
_POL_ODTWORZENIE = "centrum_backup_odtworzenie"
_POL_WYSLIJ = "centrum_backup_wyslij"
_POL_PLIKI = "centrum_backup_pliki"

#: Kolumna „Plik" (indeks 0) rozciąga się; reszta dopasowuje szerokość do
#: zawartości — ten sam wzorzec co pozostałe ekrany tabelaryczne.
_KOLUMNA_ROZCIAGANA = 0


#: Treść bannera „Co zrobi program" dla `Testuj odtworzenie` —
#: `{katalog}` podstawiane w `_testuj_odtworzenie`. Użytkownik ma
#: zobaczyć katalog docelowy PRZED potwierdzeniem, więc ścieżka
#: jest częścią tego zdania, nie tylko logu.
_SKUTKI_TEST_ODTWORZENIA = (
    "Test odtworzenia zrobi NOWY zrzut bazy i odtworzy go na czystym, PUSTYM "
    "katalogu. Backup, którego nikt nigdy nie odtworzył, nie jest backupem — "
    "to jedyny sposób sprawdzić, że kopia da się realnie otworzyć jako "
    "księga.\n\nKatalog odtworzenia: {katalog}"
)

#: To samo zdanie w oknie zdalnym: katalog odtworzenia wybiera serwer (tak samo
#: jak wiersz poleceń), więc okno nie ma jego ścieżki do pokazania.
_SKUTKI_TEST_ODTWORZENIA_ZDALNIE = (
    "Test odtworzenia zrobi NOWY zrzut bazy na serwerze i odtworzy go na "
    "czystym, PUSTYM katalogu tymczasowym serwera. Backup, którego nikt "
    "nigdy nie odtworzył, nie jest backupem — to jedyny sposób sprawdzić, że "
    "kopia da się realnie otworzyć jako księga.\n\nKatalog odtworzenia "
    "wybiera serwer."
)

#: Treść bannera dla „Wyślij do chmury" — `{plik}` podstawiane w
#: `_wyslij_do_chmury`.
_SKUTKI_WYSYLKA = (
    "Ta kopia zawiera całą księgę firmy i opuści to urządzenie. Wysyłka idzie "
    "WYŁĄCZNIE do celu wymagającego szyfrowania po stronie klienta (remote "
    "rclone typu crypt) — hasła tego remote'u program nie zna i nie ma prawa "
    "znać.\n\nPlik: {plik}"
)

#: Treść bannera dla „Wyślij pliki do chmury”: katalog 20_BIEZACE i eksporty z dane/eksport
#: idą tym samym szyfrowanym celem co zrzut bazy, więc to samo potwierdzenie.
_SKUTKI_WYSYLKA_PLIKI = (
    "Wysyłka zawiera katalog 20_BIEZACE i eksporty z dane/eksport. Pliki opuszczą to "
    "urządzenie WYŁĄCZNIE do celu wymagającego szyfrowania po stronie klienta (remote "
    "rclone typu crypt). Po wysyłce program sprawdza kopię poleceniem rclone cryptcheck."
)


class EkranCentrumBackup(QWidget):
    def __init__(self, cfg: Konfiguracja, watek: WatekBazy, parent=None) -> None:
        super().__init__(parent)
        self._cfg = cfg
        self._watek = watek
        #: Powłoka okna — wiązana LENIWIE, przy pierwszym
        #: zleceniu (patrz `dialogi.PowlokaEkranu`). Od tej pory każde
        #: zlecenie idzie przez `self._kontekst.wyslij(self._watek, ...)`
        #: zamiast `self._watek.wykonaj`, a każda odpowiedź jest
        #: sprawdzana `przyjmij` — inaczej wynik zlecony dla podmiotu A
        #: wpadałby na ekran opisany podmiotem B.
        self._kontekst = PowlokaEkranu(
            self, watek, cfg.firma_nip, self._podmiot_zmieniony
        )

        self._naglowek = naglowek_ekranu("Centrum systemu — Backup")

        # zasłona zajętości — rodzic `self` (żyje tak
        # długo jak ekran), wzorzec `bank.py::NakladkaZajetosci`.
        self._zaslona = NakladkaZajetosci(self)

        # Tryb zdalny bez połączenia: stan kopii zapasowych jest na serwerze.
        self._banner_polaczenia = BannerBezPolaczenia(
            "Przywróć połączenie i użyj „Odśwież kopię” na pasku nad ekranem; ten ekran wczyta się wtedy sam."
        )

        self._info_szyfrowanie = QLabel(
            "Zrzut lokalny w dane/backup/ jest NIESZYFROWANY. Szyfrowanie dotyczy "
            "wyłącznie wysyłki do celu w chmurze (remote rclone typu crypt)."
        )
        self._info_szyfrowanie.setWordWrap(True)

        self._kafel_ostatnia = QLabel("Ostatnia kopia: —")
        self._kafel_ostatnia.setWordWrap(True)
        self._kafel_odtworzenie = QLabel("Ostatnie udane odtworzenie: —")
        self._kafel_odtworzenie.setWordWrap(True)
        self._kafel_wysylka = QLabel("Gotowość wysyłki do chmury: —")
        self._kafel_wysylka.setWordWrap(True)

        self._model = ModelZrzutyBackup()
        self._tabela = QTableView()
        self._tabela.setModel(self._model)
        zastosuj_wyglad_tabeli(self._tabela)
        naglowek_tabeli = self._tabela.horizontalHeader()
        for kolumna in range(self._model.columnCount()):
            naglowek_tabeli.setSectionResizeMode(
                kolumna,
                QHeaderView.ResizeMode.Stretch
                if kolumna == _KOLUMNA_ROZCIAGANA
                else QHeaderView.ResizeMode.ResizeToContents,
            )

        # Brak zrzutów lokalnych pokazuje `_pusty_stan` zamiast pustej
        # tabeli (`powloka.PustyStan`).
        self._pusty_stan = PustyStan(stan=STAN_INFORMACJA, ilustracja="pusty-dokumenty")
        self._stos_tabela = QStackedWidget()
        self._stos_tabela.addWidget(self._tabela)
        self._stos_tabela.addWidget(self._pusty_stan)

        self._przycisk_kopia = QPushButton("+ Utwórz kopię")
        self._przycisk_kopia.setProperty("rola", "glowny")
        self._przycisk_integralnosc = QPushButton("Sprawdź integralność")
        self._przycisk_odtworzenie = QPushButton("Testuj odtworzenie")
        self._przycisk_odtworzenie.setEnabled(False)
        self._przycisk_wyslij = QPushButton("Wyślij do chmury")
        self._przycisk_wyslij.setEnabled(False)
        self._przycisk_pliki = QPushButton("Wyślij pliki do chmury")
        self._przycisk_pliki.setEnabled(False)
        self._przycisk_odswiez = QPushButton("Odśwież")

        pasek = QHBoxLayout()
        pasek.addWidget(self._przycisk_kopia)
        pasek.addWidget(self._przycisk_integralnosc)
        pasek.addWidget(self._przycisk_odtworzenie)
        pasek.addWidget(self._przycisk_wyslij)
        pasek.addWidget(self._przycisk_pliki)
        pasek.addStretch()
        pasek.addWidget(self._przycisk_odswiez)

        # Trzy karty stanu: każda mówi o INNEJ rzeczy,
        # którą `uslugi.backup.StanKopii` naprawdę wie — lokalne zrzuty,
        # test odtworzenia, gotowość wysyłki (patrz docstring modułu o
        # tym, czego ten ekran ŚWIADOMIE nie udaje, że wie).
        karta_ostatnia = Karta("Kopie lokalne")
        karta_ostatnia.dodaj(self._kafel_ostatnia)
        karta_ostatnia.uklad.addStretch(1)

        karta_odtworzenie = Karta("Test odtworzenia")
        karta_odtworzenie.dodaj(self._kafel_odtworzenie)
        karta_odtworzenie.uklad.addStretch(1)

        karta_wysylka = Karta("Wysyłka do chmury")
        karta_wysylka.dodaj(self._kafel_wysylka)
        karta_wysylka.uklad.addStretch(1)

        # Pomiar krawędzi na zrzucie: bez
        # współczynników rozciągania `QHBoxLayout` dzieli szerokość wg
        # naturalnego `sizeHint` każdej karty — akapit „Wysyłka do
        # chmury" (najdłuższy tekst) ciągnął swoją kartę do 481 px, gdy
        # sąsiednie miały 180/202 px. Trzy karty „Stan" są RÓWNOWAŻNE w
        # makiecie, więc dostają RÓWNY stretch (1:1:1) — długi akapit się
        # zawija (etykiety mają `setWordWrap(True)`, patrz wyżej), zamiast
        # rozpychać kolumnę.
        wiersz_kart = QHBoxLayout()
        wiersz_kart.setSpacing(styl.ODSTEP_L)
        wiersz_kart.addWidget(karta_ostatnia, 1)
        wiersz_kart.addWidget(karta_odtworzenie, 1)
        wiersz_kart.addWidget(karta_wysylka, 1)

        karta_zrzuty = Karta("Zrzuty lokalne")
        pojemnik_pasek = QWidget()
        pojemnik_pasek.setLayout(pasek)
        karta_zrzuty.dodaj(pojemnik_pasek)
        karta_zrzuty.dodaj(self._stos_tabela)

        tresc = QWidget()
        uklad_tresci = QVBoxLayout(tresc)
        uklad_tresci.setSpacing(styl.ODSTEP_L)
        uklad_tresci.addWidget(self._naglowek)
        uklad_tresci.addWidget(self._banner_polaczenia)
        uklad_tresci.addWidget(self._info_szyfrowanie)
        uklad_tresci.addLayout(wiersz_kart)
        uklad_tresci.addWidget(karta_zrzuty)

        # Szerokość (pomiar z nałożonym `styl.arkusz`): pasek
        # akcji „Zrzuty lokalne" (pięć przycisków) rozpycha
        # `minimumSizeHint` szerokości do 1241 px > 1180 — winowajcą
        # jest `pojemnik_pasek` (1187 px).
        # Przyciski NIE mają czego elidować (to komendy, nie dane) — ten
        # sam powód i to samo lekarstwo co wysokość ekranu wyżej: obszar
        # przewijania zamiast żądania pełnej szerokości treści od okna
        # nadrzędnego. Nic nie znika — pięć przycisków zostaje w tym
        # samym miejscu i kolejności.
        przewijanie = QScrollArea()
        przewijanie.setWidget(tresc)
        przewijanie.setWidgetResizable(True)
        przewijanie.setFrameShape(QScrollArea.Shape.NoFrame)

        uklad = QVBoxLayout(self)
        uklad.setContentsMargins(0, 0, 0, 0)
        uklad.addWidget(przewijanie)

        self._przycisk_kopia.clicked.connect(self._utworz_kopie)
        self._przycisk_integralnosc.clicked.connect(self._sprawdz_integralnosc)
        self._przycisk_odtworzenie.clicked.connect(self._testuj_odtworzenie)
        self._przycisk_wyslij.clicked.connect(self._wyslij_do_chmury)
        self._przycisk_pliki.clicked.connect(self._wyslij_pliki)
        self._przycisk_odswiez.clicked.connect(self.odswiez)
        self._tabela.selectionModel().selectionChanged.connect(self._selekcja_zmieniona)

        self._stan_biezacy: StanKopii | None = None
        # Stan 9, o poziom niżej niż „brak
        # aktywnych celów": cała sekcja [backup] nieobecna w config.toml.
        # Niepusty napis -> ekran pokazuje ten komunikat zamiast okna błędu
        # i blokuje akcje, które i tak by się rozbiły o ten sam
        # brakujący klucz (patrz `_blad`/`_ustaw_stan_przyciskow`).
        self._brak_konfiguracji: str = ""
        # Stan 6 (usługa zewnętrzna niedostępna):
        # zdalny cel backupu nieosiągalny — `BackupError` z kodem
        # `backup.cel_niedostepny`.
        # Niepusty napis -> ekran pokazuje powód w kaflu gotowości wysyłki i
        # wyszarza WYŁĄCZNIE „Wyślij do chmury".
        #
        # Zmierzone, które polecenia tego ekranu w ogóle dotykają sieci:
        # TYLKO `_POL_WYSLIJ` i `_POL_PLIKI`. `_POL_KOPIA` i `_POL_INTEGRALNOSC` chodzą po
        # lokalnym pliku bazy, a `_POL_ODTWORZENIE` — wbrew temu, czego
        # można by się spodziewać po nazwie „testuj odtworzenie kopii" —
        # robi zrzut i odtwarza go do katalogu próbnego NA TYM DYSKU
        # (`uslugi.backup.testuj_odtworzenie` -> `core.backup.zrob_snapshot`
        # + `probne_odtworzenie`, ani jednego wywołania rclone). Dlatego
        # awaria łącza nie ma prawa zabrać właścicielowi ani tworzenia
        # kopii, ani testu odtworzenia: to są dokładnie te czynności, które
        # w czasie awarii chmury nadal chronią jego dane.
        self._cel_niedostepny: str = ""

        self._watek.wynik_gotowy.connect(self._wynik_gotowy)
        router = self._watek.router_bledow
        router.zarejestruj(_POL_STAN, self._blad)
        router.zarejestruj(_POL_KOPIA, self._blad)
        router.zarejestruj(_POL_INTEGRALNOSC, self._blad)
        router.zarejestruj(_POL_ODTWORZENIE, self._blad)
        router.zarejestruj(_POL_WYSLIJ, self._blad)
        router.zarejestruj(_POL_PLIKI, self._blad)

    def odswiez(self) -> None:
        self._wyczysc_cel_niedostepny()
        self._kontekst.wyslij(self._watek, _POL_STAN, polecenia.pobierz_stan_kopii)

    def _zaznaczony_wiersz(self) -> ZrzutLokalny | None:
        indeksy = self._tabela.selectionModel().selectedRows()
        if not indeksy:
            return None
        return self._model.wiersz(indeksy[0].row())

    def _selekcja_zmieniona(self) -> None:
        self._ustaw_stan_przyciskow()

    def _podmiot_zmieniony(self, entity_id: str) -> None:
        """Przełączenie podmiotu czyści widok NATYCHMIAST — inaczej pod
        nazwą nowego podmiotu leżałyby przez chwilę zrzuty poprzedniego
        (każdy podmiot ma własną bazę, własny plik, własny katalog
        `dane/backup/`).

        metoda niżej woła `_ustaw_stan_
        przyciskow`, NIE `_ustaw_zajety(False)` — zlecenie w locie z
        opuszczonego podmiotu nigdy nie wróci na ten ekran (`_kontekst.
        przyjmij` odrzuci je jako zaległe), więc bez jawnego `ukryj`
        tutaj zasłona zostałaby stanem NA STAŁE. Wzorzec: `bank.py::
        _podmiot_zmieniony`."""
        self._zaslona.ukryj()
        self._stan_biezacy = None
        self._brak_konfiguracji = ""
        # Stan 6 jest per-podmiot tylko pozornie (ten sam remote rclone),
        # ale nie ma powodu ciągnąć transparentu poprzedniego podmiotu na
        # nowy — ta sama zasada, co w `faktury_zakup.py::_podmiot_zmieniony`.
        self._cel_niedostepny = ""
        self._model.ustaw_wiersze(())
        self._stos_tabela.setCurrentWidget(self._tabela)
        self._kafel_ostatnia.setText("Ostatnia kopia: —")
        self._kafel_odtworzenie.setText("Ostatnie udane odtworzenie: —")
        self._kafel_wysylka.setText("Gotowość wysyłki do chmury: —")
        self._banner_polaczenia.hide()
        self._ustaw_stan_przyciskow()

    def _wynik_gotowy(self, id_polecenia: object, wynik: object) -> None:
        # Zapadka na zaległe odpowiedzi — pierwsza instrukcja metody,
        # przed jakimkolwiek wpisem na ekran (patrz `kontekst_powloki.py`).
        if not self._kontekst.przyjmij(id_polecenia):
            return
        if id_polecenia == _POL_STAN:
            self._ustaw_zajety(False)
            self._banner_polaczenia.hide()
            self._pokaz_stan(wynik)  # type: ignore[arg-type]
        elif id_polecenia == _POL_KOPIA:
            self._ustaw_zajety(False)
            zrzut: ZrzutLokalny
            usuniete: tuple[str, ...]
            zrzut, usuniete = wynik  # type: ignore[misc]
            # Retencja jest częścią `zrob_kopie`, więc ten przycisk nie
            # tylko dokłada plik — potrafi też SKASOWAĆ stare zrzuty. Lista
            # idzie w TYM SAMYM oknie co potwierdzenie kopii (
            # [WAŻNE]): osobne okno dałoby się zamknąć nie czytając, a
            # to jedyna akcja tego ekranu, która usuwa dane. Nazwy
            # pochodzą z wiersza `backup_retencja` w dzienniku, nie z
            # rachunku w pamięci (reguła 3).
            komunikat = f"Nowy zrzut: {zrzut.nazwa_pliku}."
            if usuniete:
                komunikat += (
                    f"\n\nRetencja usunęła stare zrzuty ({len(usuniete)}):\n"
                    + "\n".join(usuniete)
                )
            QMessageBox.information(self, "Kopia utworzona", komunikat)
            self.odswiez()
        elif id_polecenia == _POL_INTEGRALNOSC:
            self._ustaw_zajety(False)
            QMessageBox.information(
                self, "Sprawdzenie integralności", f"Wynik PRAGMA integrity_check: {wynik}"
            )
        elif id_polecenia == _POL_ODTWORZENIE:
            self._ustaw_zajety(False)
            wynik_odtworzenia: WynikProbnegoOdtworzenia = wynik  # type: ignore[assignment]
            QMessageBox.information(
                self, "Test odtworzenia zakończony", wynik_odtworzenia.komunikat
            )
            self.odswiez()
        elif id_polecenia == _POL_WYSLIJ:
            self._ustaw_zajety(False)
            cele: tuple[str, ...] = wynik  # type: ignore[assignment]
            QMessageBox.information(
                self, "Wysłano do chmury", "Cele: " + ", ".join(cele)
            )
            self.odswiez()
        elif id_polecenia == _POL_PLIKI:
            self._ustaw_zajety(False)
            cele_plikow: tuple[str, ...] = wynik  # type: ignore[assignment]
            QMessageBox.information(
                self, "Wysłano pliki do chmury", "Cele: " + ", ".join(cele_plikow)
            )
            self.odswiez()

    def _pokaz_brak_konfiguracji(self, komunikat: str) -> None:
        """Stan 9: `[backup]` nieobecna w config.toml — patrz
        `BackupError` z kodem `backup.konfiguracja`. Kafle mówią wprost, dlaczego nic
        nie widać, zamiast udawać „pusty pierwotny" (stan 3), z którego
        użytkownik mógłby wywnioskować, że wystarczy kliknąć „+ Utwórz
        kopię" — a to by się rozbiło o ten sam brakujący klucz."""
        self._stan_biezacy = None
        self._brak_konfiguracji = komunikat
        self._model.ustaw_wiersze(())
        # Celowo TABELA (pusta), nie `_pusty_stan` — patrz docstring wyżej,
        # ten stan nie wolno mylić z stanem 3 (pusty pierwotny).
        self._stos_tabela.setCurrentWidget(self._tabela)
        self._kafel_ostatnia.setText(f"Ostatnia kopia: nie można sprawdzić — {komunikat}")
        self._kafel_odtworzenie.setText(
            f"Ostatnie udane odtworzenie: nie można sprawdzić — {komunikat}"
        )
        self._kafel_wysylka.setText(
            f"Gotowość wysyłki do chmury: nie można sprawdzić — {komunikat}"
        )
        self._ustaw_stan_przyciskow()

    def _pokaz_stan(self, stan: StanKopii) -> None:
        self._stan_biezacy = stan
        self._brak_konfiguracji = ""
        self._model.ustaw_wiersze(stan.zrzuty)

        if stan.zrzuty:
            self._kafel_ostatnia.setText(f"Ostatnia kopia: {stan.zrzuty[0].data_tekst}")
            self._stos_tabela.setCurrentWidget(self._tabela)
        else:
            self._kafel_ostatnia.setText(
                "Ostatnia kopia: brak. Nie zrobiono jeszcze żadnej kopii zapasowej — "
                "baza istnieje w jednym egzemplarzu."
            )
            # Stan 3 (pusty pierwotny) — pusta tabela ustępuje
            # wyjaśnieniu (`powloka.PustyStan`).
            self._pusty_stan.ustaw(
                STAN_INFORMACJA,
                "pusty-dokumenty",
                naglowek="Brak zrzutów lokalnych",
                opis=(
                    "Nie zrobiono jeszcze żadnej kopii zapasowej — baza "
                    "istnieje w jednym egzemplarzu. Użyj „+ Utwórz kopię”."
                ),
            )
            self._stos_tabela.setCurrentWidget(self._pusty_stan)

        if stan.ostatnie_odtworzenie:
            self._kafel_odtworzenie.setText(
                f"Ostatnie udane odtworzenie: {stan.ostatnie_odtworzenie}"
            )
        else:
            self._kafel_odtworzenie.setText(
                "Ostatnie udane odtworzenie: nigdy. Żadna kopia nie została jeszcze "
                "próbnie odtworzona — backup, którego nikt nie odtworzył, nie jest "
                "backupem."
            )

        aktywne = [c for c in stan.cele if c.aktywny]
        if not aktywne:
            self._kafel_wysylka.setText(
                "Gotowość wysyłki do chmury: brak aktywnych celów backupu w "
                "config.toml — kopia zostaje wyłącznie na tym dysku."
            )
        elif stan.crypt_gotowy:
            nazwy = ", ".join(c.nazwa for c in aktywne)
            self._kafel_wysylka.setText(f"Gotowość wysyłki do chmury: gotowa ({nazwy}).")
        else:
            self._kafel_wysylka.setText(
                f"Gotowość wysyłki do chmury: zablokowana — {stan.powod_blokady_wysylki}"
            )

        self._ustaw_stan_przyciskow()

    def _ustaw_stan_przyciskow(self, zajety: bool = False) -> None:
        stan = self._stan_biezacy
        ma_zrzuty = stan is not None and bool(stan.zrzuty)
        wiersz_zaznaczony = self._zaznaczony_wiersz() is not None
        ma_cele = stan is not None and any(c.aktywny for c in stan.cele)
        # UWAGA: `stan.crypt_gotowy` jest PRAWDZIWE, gdy `stan.cele` jest
        # PUSTE — `uslugi.backup.stan_kopii` liczy `wymaga_szyfrowania =
        # any` po pustej krotce, więc bez żadnego celu nie ma czego
        # blokować. „Gotowość szyfrowania" to nie to samo, co „jest dokąd
        # wysłać" — stąd `ma_cele` jako osobny warunek, nie tylko wpleciony
        # w tekst kafla (patrz `_pokaz_stan`), ale i w sam przycisk.
        crypt_gotowy = stan is not None and stan.crypt_gotowy
        brak_konfiguracji = bool(self._brak_konfiguracji)

        # Stan 9: `+ Utwórz kopię` rozbiłoby się o ten sam
        # brakujący klucz (`core.backup.zrob_snapshot` indeksuje
        # `[backup].zrzuty_katalog_lokalny` bez `.get`) — wyłączone Z
        # PODANYM POWODEM, nie ukryte. `Sprawdź integralność` i `Odśwież`
        # nie dotykają `[backup]` (patrz `uslugi.backup.sprawdz_
        # integralnosc` — tylko `conn`), więc zostają aktywne, żeby dało
        # się sprawdzić bazę i spróbować odświeżyć po poprawieniu
        # config.toml bez zamykania programu.
        self._przycisk_kopia.setEnabled(not zajety and not brak_konfiguracji)
        self._przycisk_kopia.setToolTip(self._brak_konfiguracji)
        self._przycisk_integralnosc.setEnabled(not zajety)
        self._przycisk_odswiez.setEnabled(not zajety)

        # Stan 7 (blokada regulaminowa): wyłączone Z PODANYM POWODEM,
        # nigdy ukryte.
        self._przycisk_odtworzenie.setEnabled(not zajety and ma_zrzuty)
        if brak_konfiguracji:
            self._przycisk_odtworzenie.setToolTip(self._brak_konfiguracji)
        else:
            self._przycisk_odtworzenie.setToolTip(
                "" if ma_zrzuty else "Brak zrzutów lokalnych do przetestowania."
            )

        # Stan 6: `_cel_niedostepny` wchodzi TYLKO tutaj — pozostałe
        # przyciski tego ekranu nie dotykają sieci (patrz `__init__`).
        wyslij_mozliwy = (
            not zajety
            and ma_zrzuty
            and wiersz_zaznaczony
            and ma_cele
            and crypt_gotowy
            and not self._cel_niedostepny
        )
        self._przycisk_wyslij.setEnabled(wyslij_mozliwy)
        if self._cel_niedostepny:
            # Pierwszy w kolejności powodów: jest najświeższy i jako jedyny
            # mówi o czymś poza programem. Pozostałe warunki niżej opisują
            # konfigurację i zaznaczenie — one się nie zmieniły przez to,
            # że łącze padło, więc pokazanie ich tutaj kierowałoby
            # właściciela do poprawiania czegoś, co jest w porządku.
            powod = (
                "Zdalny cel backupu jest nieosiągalny — "
                f"{self._cel_niedostepny} Kliknij „Odśwież”, aby spróbować ponownie."
            )
        elif not ma_zrzuty:
            powod = "Brak zrzutów lokalnych do wysłania."
        elif not wiersz_zaznaczony:
            powod = "Zaznacz zrzut w tabeli, żeby go wysłać."
        elif not ma_cele:
            powod = (
                "Brak aktywnych celów backupu w config.toml — kopia zostaje "
                "wyłącznie na tym dysku."
            )
        elif not crypt_gotowy:
            powod = stan.powod_blokady_wysylki if stan is not None else ""
        else:
            powod = ""
        self._przycisk_wyslij.setToolTip(powod)

        # Pliki idą do tego samego celu crypt co zrzut, ale nie potrzebują zaznaczonego wiersza.
        self._przycisk_pliki.setEnabled(
            not zajety and ma_cele and crypt_gotowy and not self._cel_niedostepny
        )
        if self._cel_niedostepny:
            powod_plikow = (
                "Zdalny cel backupu jest nieosiągalny. "
                f"{self._cel_niedostepny} Kliknij „Odśwież”, aby spróbować ponownie."
            )
        elif not ma_cele:
            powod_plikow = "Brak aktywnych celów backupu w config.toml, więc nie ma dokąd wysłać plików."
        elif not crypt_gotowy:
            powod_plikow = stan.powod_blokady_wysylki if stan is not None else ""
        else:
            powod_plikow = ""
        self._przycisk_pliki.setToolTip(powod_plikow)

    def _ustaw_zajety(self, zajety: bool) -> None:
        self._ustaw_stan_przyciskow(zajety)
        if zajety:
            self._zaslona.pokaz("Wczytywanie danych…")
        else:
            self._zaslona.ukryj()

    def _blad(self, id_polecenia: object, wyjatek: BaseException) -> None:
        #: `_wynik_gotowy` wyżej ma tę zapadkę, `_blad` jej nie
        # miała — błąd zaległego zlecenia (z podmiotu, który właściciel
        # już opuścił) pokazywałby kafle/okno komunikatu opisujące
        # podmiot, który nie jest już na ekranie.
        if not self._kontekst.przyjmij(id_polecenia):
            return
        self._ustaw_zajety(False)
        # Stan 9: `[backup]` nieobecna w
        # config.toml jest stanem startowym każdej świeżej instalacji, NIE
        # awarią — ekran pokazuje to trwale w kaflach
        # (`_pokaz_brak_konfiguracji`), zamiast oknem błędu, które
        # właściciel musiałby zamknąć przy każdym uruchomieniu programu
        # zanim cokolwiek zobaczy. `BackupError` z kodem `backup.konfiguracja`
        # jest nazwaną odmową domenową podniesioną u źródła (`core.backup.
        # katalog_zrzutow_lokalny`), nie zgadywaniem po typie wyjątku z
        # indeksowania słownika. Dotyczy wyłącznie `_POL_STAN` (odczyt
        # startowy) — akcje mutujące (`_POL_KOPIA`/`_POL_ODTWORZENIE`/
        # `_POL_WYSLIJ`) nie mogą już dostać tego wyjątku, bo przyciski są
        # wtedy wyłączone (patrz `_ustaw_stan_przyciskow`); gdyby mimo to
        # dostały, spadają na zwykłe okno błędu niżej.
        if id_polecenia == _POL_STAN and (
            isinstance(wyjatek, BackupError) and wyjatek.kod == "backup.konfiguracja"
        ):
            self._pokaz_brak_konfiguracji(str(wyjatek))
            return
        # Tryb zdalny bez połączenia: o braku połączenia mówi pasek kopii,
        # ekran pokazuje stan zamiast okna błędu (patrz `gui.bez_polaczenia`).
        if id_polecenia == _POL_STAN and self._banner_polaczenia.pokaz_gdy_brak_polaczenia(wyjatek):
            return
        # Stan 6, nie stan 5. `BackupError` z kodem `backup.cel_niedostepny`,
        # podnoszony u źródła w `core.backup` przy timeoucie rclone i przy
        # jego kodzie wyjścia 5, znaczy „zdalny cel nieosiągalny" — czyli
        # awarię PRZEJŚCIOWĄ, po której nie ma czego poprawiać w programie
        # ani w config.toml. Trzy sytuacje, które do dziś wyglądały na tym
        # ekranie identycznie, mają teraz trzy różne wnioski: „poczekaj"
        # (tu), „popraw config" (`BackupError` z kodem `backup.konfiguracja`
        # o remote crypt), „kopia jest podejrzana" (`rclone cryptcheck` wykrył
        # niezgodność).
        # Świadomie bez `pokaz_blad_domenowy`: w stanie 6 dane lokalne
        # zostają widoczne, a tabela zrzutów lokalnych jest
        # w czasie awarii chmury najważniejszą rzeczą na tym ekranie.
        if isinstance(wyjatek, BackupError) and wyjatek.kod == "backup.cel_niedostepny":
            self._pokaz_cel_niedostepny(str(wyjatek))
            return
        pokaz_blad_domenowy(self, wyjatek)

    def _pokaz_cel_niedostepny(self, komunikat: str) -> None:
        self._cel_niedostepny = komunikat
        self._kafel_wysylka.setText(
            "Gotowość wysyłki do chmury: CEL NIEOSIĄGALNY — " + komunikat
        )
        self._ustaw_stan_przyciskow()

    def _wyczysc_cel_niedostepny(self) -> None:
        # Zdejmowane przez „Odśwież" (gest „spróbuj ponownie" wskazany w
        # kaflu) i przez każdą udaną wysyłkę. Sam odczyt stanu jest
        # lokalny, więc NIE dowodzi powrotu łączności — dowodzi jej
        # dopiero następna udana wysyłka; odblokowanie przycisku jest tu
        # po to, żeby ta próba mogła w ogóle wystartować.
        self._cel_niedostepny = ""

    def _utworz_kopie(self) -> None:
        # Bez okna potwierdzenia: operacja tylko dokłada plik, niczego
        # nie nadpisuje.
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_KOPIA,
            polecenia.zrob_kopie_zapasowa,
            opis="Ręczne utworzenie kopii zapasowej bazy.",
        )

    def _sprawdz_integralnosc(self) -> None:
        # NIE — odczyt z zapisem śladu, nic nie zmienia w księdze.
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_INTEGRALNOSC,
            polecenia.sprawdz_integralnosc_bazy,
            opis="Sprawdzenie integralności bazy (PRAGMA integrity_check).",
        )

    def _katalog_probny(self) -> Path:
        znacznik = datetime.now().strftime("%Y%m%dT%H%M%S")
        return self._cfg.katalog_glowny / "dane" / "probne-odtworzenie" / znacznik

    def _testuj_odtworzenie(self) -> None:
        zdalnie = self._watek.tryb_zdalny
        katalog = self._katalog_probny()
        # Z potwierdzeniem: użytkownik musi zobaczyć katalog
        # docelowy przed potwierdzeniem. Jedyna droga do czerwonego
        # przycisku w tym programie (`dialogi.potwierdz_nieodwracalne`) —
        # operacja nieodwracalna ma własne, czerwone potwierdzenie.
        if not potwierdz_nieodwracalne(
            self,
            "Potwierdź test odtworzenia kopii",
            skutki=(
                _SKUTKI_TEST_ODTWORZENIA_ZDALNIE
                if zdalnie
                else _SKUTKI_TEST_ODTWORZENIA.format(katalog=katalog)
            ),
            napis_potwierdzenia="Testuj odtworzenie",
        ):
            return
        self._ustaw_zajety(True)
        if zdalnie:
            # Katalog próby wybiera serwer; ścieżka laptopa nie idzie do łącza.
            self._kontekst.wyslij(
                self._watek,
                _POL_ODTWORZENIE,
                polecenia.testuj_odtworzenie_kopii,
                opis="Test odtworzenia kopii bazy na katalogu próbnym serwera.",
            )
            return
        self._kontekst.wyslij(
            self._watek,
            _POL_ODTWORZENIE,
            polecenia.testuj_odtworzenie_kopii,
            katalog,
            opis=f"Test odtworzenia kopii bazy na katalogu próbnym {katalog}.",
        )

    def _wyslij_pliki(self) -> None:
        # Z potwierdzeniem: katalog roboczy i eksporty opuszczają maszynę.
        if not potwierdz_nieodwracalne(
            self,
            "Potwierdź wysyłkę plików do chmury",
            skutki=_SKUTKI_WYSYLKA_PLIKI,
            napis_potwierdzenia="Wyślij pliki",
        ):
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_PLIKI,
            polecenia.wyslij_pliki_do_celow,
            opis="Wysyłka plików (20_BIEZACE i dane/eksport) do celów backupu.",
        )

    def _sciezka_wybranego_zrzutu(self, wiersz: ZrzutLokalny) -> Path:
        # przez `katalog_zrzutow_lokalny` (nie indeksowanie wprost)
        # — inaczej docstring tej funkcji w `core/backup.py`, mówiący, że
        # jest JEDYNYM miejscem czytającym ten klucz, byłby fałszywy.
        # Nieosiągalne dziś w normalnym biegu UI (przycisk „Wyślij do
        # chmury" wymaga `_stan_biezacy is not None`, czyli `[backup]`
        # istniało przy ostatnim udanym odczycie) nie jest powodem, żeby
        # to zostawić — ta kategoria zdań już się w tym repo myliła.
        if self._watek.tryb_zdalny:
            # Zrzut leży w katalogu zrzutów serwera, którego okno nie zna:
            # sama nazwa pliku, katalog dokłada wykonawca na serwerze.
            return Path(wiersz.nazwa_pliku)
        podkatalog = katalog_zrzutow_lokalny(self._cfg)
        return self._cfg.katalog_glowny / podkatalog / wiersz.nazwa_pliku

    def _wyslij_do_chmury(self) -> None:
        wiersz = self._zaznaczony_wiersz()
        if wiersz is None:
            return
        # Z potwierdzeniem: dane finansowe opuszczają maszynę.
        if not potwierdz_nieodwracalne(
            self,
            "Potwierdź wysyłkę kopii do chmury",
            skutki=_SKUTKI_WYSYLKA.format(plik=wiersz.nazwa_pliku),
            napis_potwierdzenia="Wyślij do chmury",
        ):
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_WYSLIJ,
            polecenia.wyslij_kopie_do_celow,
            self._sciezka_wybranego_zrzutu(wiersz),
            opis=f"Wysyłka kopii bazy ({wiersz.nazwa_pliku}) do celów backupu.",
        )
