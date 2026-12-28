"""Ekran Środki trwałe:
ewidencja, przyjęcie środka trwałego, plan odpisów i informacja, które
odpisy trafiły już do księgi.

Zasada: ewidencja środków trwałych nie wchodzi do remanentu. To dwie
różne rzeczy i interfejs ich nie zaciera —
ten ekran pokazuje WYŁĄCZNIE `kpir.srodki_trwale.wszystkie_srodki_trwale`,
nigdy nic z remanentu, i nie oferuje żadnej akcji remanentowej.

"Odpis amortyzacyjny jest wpisem w księdze [...] więc idzie przez
`uslugi`" — przycisk "Zaksięguj odpis" woła WYŁĄCZNIE
`polecenia.zaksieguj_odpis`, nigdy `kpir.srodki_trwale.zaksieguj_odpis`
wprost. Od tamten adapter rozgałęzia się po rodzaju księgi:
KPiR dostaje `uslugi.kpir.zaksieguj_odpis_i_eksportuj` (wpis w kolumnie
15), księgi rachunkowe — `uslugi.ksiegi.zaksieguj_odpis_amortyzacyjny`
(dekret). Ekran o tym wyborze nie decyduje i nie ma prawa decydować;
zmienia się tylko to, jaki ślad nazywa jego komunikat
(`_slad_odpisu`)."""

from __future__ import annotations

from typing import Any

from PySide6.QtWidgets import (

    QDialog,
    QHeaderView,
    QInputDialog,
    QLabel,
    QMessageBox,
    QPushButton,
    QStackedWidget,
    QTableView,
    QWidget,
)

from datetime import date
from pathlib import Path

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.kwoty import parsuj_kwote, parsuj_procent
from eliczydlo.gui import polecenia
from eliczydlo.gui.dialogi import PowlokaEkranu, pokaz_blad_domenowy
from eliczydlo.gui.dialogi_srodki_trwale import (
    NaprawaLimituDialog,
    PlanOdpisowDialog,
    PrzyjmijSrodekDialog,
    UzupelnijDaneJpkStDialog,
    ZakupNieSrodekDialog,
    ZaksiegujOdpisDialog,
    ZbadzSkladnikDialog,
    WyposazenieDialog,
    TekstDoOdczytuDialog,
    ZmienStawkeDialog,
)
from eliczydlo.gui.model_srodki_trwale import ModelSrodkiTrwale
from eliczydlo.gui.pliki_zdalne import PanelPlikowSerwera, opis_pliku
from eliczydlo.gui.powloka import (

    STAN_INFORMACJA,
    NakladkaZajetosci,
    PustyStan,
    naglowek_ekranu,
    zastosuj_wyglad_tabeli,
)
from eliczydlo.gui.uklady import RzadZawijany, uklad_przewijany
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.kpir.srodki_trwale import opis_zapisu_zbycia
from eliczydlo.uslugi.kpir import WynikZbyciaSkladnika
from eliczydlo.uslugi.ksiegi_dokumenty import prowadzi_ksiegi_handlowe

_POL_LISTA = "srodki_trwale_lista"
_POL_PLAN = "srodki_trwale_plan"
_POL_PRZYJMIJ = "srodki_trwale_przyjmij"
_POL_LISTA_FAKTUR = "srodki_trwale_faktury_do_przyjecia"
_POL_NIE_SRODEK = "srodki_trwale_nie_srodek"
_POL_LISTA_DO_NIE_SRODEK = "srodki_trwale_lista_do_nie_srodek"
_POL_ZAKSIEGUJ_ODPIS = "srodki_trwale_zaksieguj_odpis"
_POL_STORNUJ_ODPIS = "srodki_trwale_stornuj_odpis"
_POL_ZBADZ = "srodki_trwale_zbadz"
_POL_LISTA_WPISOW_ZBYCIA = "srodki_trwale_wpisy_faktur_do_zbycia"
_POL_JPK_ST = "srodki_trwale_jpk_st"
_POL_ZMIEN_STAWKE = "srodki_trwale_zmien_stawke"
_POL_SAMOCHOD = "srodki_trwale_samochod"
_POL_NAPRAWA_PODGLAD = "srodki_trwale_naprawa_podglad"
_POL_NAPRAWA_ZATWIERDZ = "srodki_trwale_naprawa_zatwierdz"
_POL_EKSPORT = "srodki_trwale_eksport"


def _slad_odpisu(wynik) -> str:
    """Komunikat nazywający ślad, który NAPRAWDĘ powstał.

    Adapter `polecenia.zaksieguj_odpis` rozgałęzia się po rodzaju
    księgi, więc wynik ma jeden z dwóch kształtów: `WynikOdpisu` toru
    KPiR (pole `kpir_wpis_id`) albo toru ksiąg (`dekret_id`,
    `konto_umorzenia`). Okno pytające bezwarunkowo o `kpir_wpis_id`
    obiecywałoby spółce wiersz w tabeli, której ta operacja nie
    dotknęła — a reguła twarda 3 mówi, że dowodem jest wiersz w bazie,
    więc komunikat ma wskazywać TEN wiersz, który powstał.

    Rozpoznanie idzie po KSZTAŁCIE wyniku, nie po `cfg`: ekran nie ma
    prawa drugi raz rozstrzygać wyboru, który zapadł w powłoce —
    dwa rozstrzygnięcia to dwa miejsca, w których mogą się rozjechać."""
    wpis_kpir = getattr(wynik, "kpir_wpis_id", None)
    if wpis_kpir is not None:
        return f"Wpis w księdze: kpir_wpis id={wpis_kpir}."
    return (
        f"Dekret {wynik.dekret_id}: Wn 400, Ma {wynik.konto_umorzenia} — "
        f"{wynik.kwota} zł za {wynik.miesiac}. Bez wpisu w KPiR."
    )


#: Kolumna "Nazwa" (indeks 0) ma stałą szerokość, a nie resztę miejsca: rozciągana przy
#: ośmiu kolumnach dopasowanych do treści ściskała się do ~48 px i pokazywała samo "…".
#: Suma szerokości przekracza budżet stosu, więc tabela przewija się w poziomie, a nazwa,
#: data i stawka zostają całe.

#: Szerokość: przy
#: realnym budżecie stosu (~900 px przy oknie 1180x820) osiem kolumn na
#: `ResizeMode.Stretch`+`ResizeToContents` liczyło swoją NATURALNĄ
#: szerokość z pełnej, NIEskróconej etykiety nagłówka („Dotychczasowe
#: odpisy" = 172 px, „Wartość początkowa" = 158 px) — etykieta, nie
#: treść komórki (liczba w PLN rzadko przekracza 12 znaków), więc suma
#: ośmiu kolumn regularnie przebijała budżet o kilka pikseli, dając
#: poziomy scroll. `ElideRight` na nagłówku (`zastosuj_wyglad_tabeli`)
#: już bezpiecznie skraca WIDOK etykiety — ale nie zmniejsza, ile miejsca
#: `ResizeToContents` sobie ZARIA na starcie. Stałe szerokości niżej są
#: dobrane pod TREŚĆ komórki (kwota, data, procent), z zapasem — nagłówek
#: dłuższy niż kolumna dostaje "…", dane nigdy nie są ucinane.
_SZEROKOSC_KOLUMNY: dict[int, int] = {
    0: 200,  # Nazwa
    1: 55,   # KŚT
    2: 125,  # Data przyjęcia
    3: 115,  # Wartość początkowa
    4: 90,   # Metoda
    5: 90,   # Stawka roczna
    6: 105,  # Odpis miesięczny
    7: 105,  # Dotychczasowe odpisy
    8: 105,  # Wartość netto
    9: 105,  # Zbycie
}


class EkranSrodkiTrwale(QWidget):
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
            self, watek, cfg.firma_nip, self._podmiot_zmieniony, na_odswiezenie_kopii=self.odswiez
        )
        #: Składnik, którego dotyczy zbycie w toku: lista wpisów faktur przychodzi
        #: z wątku osobno, a dialog potrzebuje tego samego wiersza co na starcie.
        self._wiersz_zbycia: Any = None

        # `naglowek_ekranu` zamiast `<h2>`.
        self._naglowek = naglowek_ekranu("Środki trwałe")
        self._model = ModelSrodkiTrwale()
        self._tabela = QTableView()
        self._tabela.setModel(self._model)
        # Ekran przewija się w całości (`uklad_przewijany`), więc tabela trzyma wysokość do czytania.
        self._tabela.setMinimumHeight(200)
        # Wygląd wspólny dla wszystkich tabel programu (wiersz 44 px,
        # wyraźny nagłówek, zaznaczenie całego wiersza) — patrz
        # `gui.powloka.zastosuj_wyglad_tabeli`. Ustawia też
        # `EditTrigger.NoEditTriggers`/`SelectRows`/`SingleSelection`,
        # więc trzy linie, które to robiły ręcznie, są zbędne.
        zastosuj_wyglad_tabeli(self._tabela)
        naglowek_tabeli = self._tabela.horizontalHeader()
        for kolumna in range(self._model.columnCount()):
            # `Interactive`, nie `ResizeToContents` — patrz komentarz
            # przy `_SZEROKOSC_KOLUMNY`. Właściciel może dalej ręcznie
            # poszerzyć kolumnę myszą, ale start jest pod treść
            # komórki, nie pod pełną etykietę nagłówka.
            naglowek_tabeli.setSectionResizeMode(kolumna, QHeaderView.ResizeMode.Interactive)
            naglowek_tabeli.resizeSection(kolumna, _SZEROKOSC_KOLUMNY[kolumna])

        self._przycisk_przyjmij = QPushButton("Przyjmij środek trwały")
        # JEDEN przycisk pierwszorzędny na ekran — jedyny
        # zawsze dostępny (reszta wymaga zaznaczonego wiersza), więc to
        # naturalny punkt startowy tego ekranu.
        self._przycisk_przyjmij.setProperty("rola", "glowny")
        self._przycisk_plan = QPushButton("Plan odpisów")
        self._przycisk_plan.setEnabled(False)
        self._przycisk_eksport = QPushButton("Eksportuj ewidencję")
        self._przycisk_eksport.clicked.connect(self._eksportuj_ewidencje)
        self._przycisk_wyposazenie = QPushButton("Wyposażenie…")
        self._przycisk_wyposazenie.setToolTip(
            "Ewidencja wyposażenia: lista pozycji i dopisanie nowej. Każde pole wpisuje się ręcznie."
        )
        self._przycisk_wyposazenie.clicked.connect(self._otworz_wyposazenie)
        # Ewidencja wyposażenia towarzyszy KPiR: spółka na księgach handlowych przycisku nie widzi.
        self._przycisk_wyposazenie.setVisible(not prowadzi_ksiegi_handlowe(self._cfg))
        self._przycisk_zaksieguj = QPushButton("Zaksięguj odpis")
        self._przycisk_zaksieguj.setEnabled(False)
        self._przycisk_storno = QPushButton("Storno odpisu…")
        self._przycisk_storno.setEnabled(False)
        # Storno odpisu to tor KPiR. Spółka na księgach handlowych storno dekretu robi na ekranie Dziennika,
        # a usługa tu zawsze odmawia, więc przycisk jej nie pokazujemy.
        self._przycisk_storno.setVisible(not prowadzi_ksiegi_handlowe(self._cfg))
        self._przycisk_stawka = QPushButton("Stawka na rok…")
        self._przycisk_stawka.setEnabled(False)
        self._przycisk_zbadz = QPushButton("Zbądź składnik…")
        self._przycisk_zbadz.setEnabled(False)
        self._przycisk_samochod = QPushButton("Dane samochodu…")
        self._przycisk_samochod.setEnabled(False)
        # Napęd i CO2 czyta tylko tor ksiąg handlowych (`uslugi.ksiegi`). W KPiR odpis liczy kategoria z
        # przyjęcia, więc przycisk w JDG zapisywałby dane, których odpis nie używa.
        self._przycisk_samochod.setVisible(prowadzi_ksiegi_handlowe(self._cfg))
        # Naprawa nkup z limitu odpisów samochodu to ten sam tor co „Dane samochodu…”: liczy ją usługa spółki.
        self._przycisk_naprawa = QPushButton("Napraw limit samochodu…")
        self._przycisk_naprawa.setEnabled(False)
        self._przycisk_naprawa.setToolTip(
            "Podgląd nkup z limitu odpisów samochodu. Zatwierdzenie zapisuje ten sam plan, o ile stan się nie zmieni."
        )
        self._przycisk_naprawa.setVisible(prowadzi_ksiegi_handlowe(self._cfg))
        self._przycisk_jpk_st = QPushButton("Uzupełnij metadane JPK_ST…")
        self._przycisk_jpk_st.setEnabled(False)
        # Zakup z flagą środka, który był towarem: zamyka pozycję skrzynki.
        self._przycisk_nie_srodek = QPushButton("Zakup to towar, nie środek…")
        self._przycisk_nie_srodek.setToolTip(
            "Zamyka pozycję skrzynki wpisem w dzienniku. Koszt w KPiR zostaje bez zmian."
        )
        self._przycisk_odswiez = QPushButton("Odśwież")

        # Pasek przycisków w jednym wierszu rozpychał okno. `RzadZawijany` przenosi przyciski do następnej linii,
        # gdy nie mieszczą się w szerokości ekranu.
        pasek = RzadZawijany()
        pasek.addWidget(self._przycisk_przyjmij)
        pasek.addWidget(self._przycisk_plan)
        pasek.addWidget(self._przycisk_zaksieguj)
        pasek.addWidget(self._przycisk_storno)
        pasek.addWidget(self._przycisk_stawka)
        pasek.addWidget(self._przycisk_zbadz)
        pasek.addWidget(self._przycisk_samochod)
        pasek.addWidget(self._przycisk_naprawa)
        pasek.addWidget(self._przycisk_jpk_st)
        pasek.addWidget(self._przycisk_nie_srodek)
        pasek.addWidget(self._przycisk_eksport)
        pasek.addWidget(self._przycisk_wyposazenie)
        pasek.addStretch()
        pasek.addWidget(self._przycisk_odswiez)

        # Stan 3 —
        #: pusta ewidencja może znaczyć wyłącznie „nic jeszcze nie
        #: przyjęto": ten ekran nie ma żadnego filtra na tabeli (patrz
        #: docstring modułu — WYŁĄCZNIE `wszystkie_srodki_trwale`), więc
        #: stanu 4 (pusty PO filtrze) tu w ogóle nie ma. Stan 6 też nie —
        #: ekran nie odpytuje żadnej usługi zewnętrznej (wszystkie
        #: polecenia z `polecenia.py` wołane stąd czytają/piszą wyłącznie
        #: lokalną bazę; zmierzone przez grep za `httpx`/klientem sieciowym
        #: w tym pliku — zero trafień).
        #:
        #: Redesign (weryfikacja bram): tabela jest ZASTĘPOWANA
        #: ilustrowanym `PustyStan` (`self._stos`, `QStackedWidget`),
        #: wzorem `screens/ksiegi_dziennik.py` — nie tylko opisana obok
        #: gołą etykietą. `_stos` zostaje na `_tabela` (nie na
        #: `_pusty_stan`) dopóki odpowiedź z bazy nie POTWIERDZI pustej
        #: ewidencji — przełączenie podmiotu samo w sobie nie jest takim
        #: potwierdzeniem (patrz `_podmiot_zmieniony`).
        self._pusty_stan = PustyStan(stan=STAN_INFORMACJA, ilustracja="pusty-dokumenty")
        self._stos = QStackedWidget()
        self._stos.addWidget(self._tabela)
        self._stos.addWidget(self._pusty_stan)

        # Ekran wyższy niż okno przewija się w pionie, dzięki temu okno zostaje 1180 x 820 px.
        uklad = uklad_przewijany(self)
        uklad.addWidget(self._naglowek)
        uklad.addLayout(pasek)
        # Eksporty zapisane przez serwer (tryb zdalny): pobranie do katalogu podręcznego i otwarcie.
        self._panel_eksportu = PanelPlikowSerwera(watek, self, nazwa_rodzaju="eksport")
        self._panel_eksportu.setObjectName("srodki_trwale_eksport_serwera")
        uklad.addWidget(self._panel_eksportu)
        uklad.addWidget(self._stos, 1)

        self._przycisk_przyjmij.clicked.connect(self._przyjmij_srodek)
        self._przycisk_plan.clicked.connect(self._pokaz_plan)
        self._przycisk_zaksieguj.clicked.connect(self._zaksieguj_odpis)
        self._przycisk_storno.clicked.connect(self._stornuj_odpis)
        self._przycisk_stawka.clicked.connect(self._zmien_stawke)
        self._przycisk_zbadz.clicked.connect(self._zbadz_skladnik)
        self._przycisk_samochod.clicked.connect(self._ustaw_dane_samochodu)
        self._przycisk_naprawa.clicked.connect(self._pokaz_naprawe_limitu)
        self._przycisk_jpk_st.clicked.connect(self._uzupelnij_jpk_st)
        self._przycisk_nie_srodek.clicked.connect(self._oznacz_nie_srodek)
        self._przycisk_odswiez.clicked.connect(self.odswiez)
        self._tabela.selectionModel().selectionChanged.connect(self._selekcja_zmieniona)

        # wzorem `bank.py`. Rodzic jest `self` (żyje tak
        # długo, jak ekran) — patrz pułapka opisana przy `NakladkaZajetosci`
        # w `powloka.py`.
        self._zaslona = NakladkaZajetosci(self)

        self._watek.wynik_gotowy.connect(self._wynik_gotowy)
        router = self._watek.router_bledow
        router.zarejestruj(_POL_LISTA, self._blad)
        router.zarejestruj(_POL_PLAN, self._blad)
        router.zarejestruj(_POL_PRZYJMIJ, self._blad)
        router.zarejestruj(_POL_LISTA_FAKTUR, self._blad)
        router.zarejestruj(_POL_LISTA_DO_NIE_SRODEK, self._blad)
        router.zarejestruj(_POL_NIE_SRODEK, self._blad)
        router.zarejestruj(_POL_LISTA_WPISOW_ZBYCIA, self._blad)
        router.zarejestruj(_POL_ZAKSIEGUJ_ODPIS, self._blad)
        router.zarejestruj(_POL_STORNUJ_ODPIS, self._blad)
        router.zarejestruj(_POL_ZBADZ, self._blad)
        router.zarejestruj(_POL_JPK_ST, self._blad)
        router.zarejestruj(_POL_EKSPORT, self._blad)
        router.zarejestruj(_POL_ZMIEN_STAWKE, self._blad)
        router.zarejestruj(_POL_SAMOCHOD, self._blad)
        router.zarejestruj(_POL_NAPRAWA_PODGLAD, self._blad)
        router.zarejestruj(_POL_NAPRAWA_ZATWIERDZ, self._blad)

    def odswiez(self) -> None:
        self._kontekst.wyslij(self._watek, _POL_LISTA, polecenia.pobierz_srodki_trwale)

    def _zaznaczony_wiersz(self):
        indeksy = self._tabela.selectionModel().selectedRows()
        if not indeksy:
            return None
        return self._model.wiersz(indeksy[0].row())

    def _selekcja_zmieniona(self) -> None:
        wiersz = self._zaznaczony_wiersz()
        self._przycisk_plan.setEnabled(wiersz is not None)
        self._przycisk_zaksieguj.setEnabled(wiersz is not None)
        self._przycisk_storno.setEnabled(wiersz is not None)
        self._przycisk_stawka.setEnabled(wiersz is not None)
        self._przycisk_samochod.setEnabled(wiersz is not None)
        self._przycisk_naprawa.setEnabled(wiersz is not None)
        # „Zbądź" wyłączony Z POWODEM, gdy składnik jest już zbyty —
        # `zbadz_skladnik` i tak by odmówił (`KpirError`, kod `kpir.zbycie_niemozliwe`,
        # ewidencja nie zna cofania), ale bramka widoczna PRZED
        # kliknięciem jest tańsza niż okno błędu po nim (punkt
        # 1 — ta sama zasada zastosowana tu). Metadane JPK_ST wolno
        # uzupełniać niezależnie od zbycia — opisują NABYCIE, nie los
        # składnika dziś.
        mozna_zbyc = wiersz is not None and wiersz.data_zbycia is None
        self._przycisk_zbadz.setEnabled(mozna_zbyc)
        self._przycisk_zbadz.setToolTip(
            ""
            if mozna_zbyc or wiersz is None
            else f"Składnik jest już zbyty ({wiersz.data_zbycia})."
        )
        self._przycisk_jpk_st.setEnabled(wiersz is not None)

    def _podmiot_zmieniony(self, entity_id: str) -> None:
        """Przełączenie podmiotu czyści ewidencję NATYCHMIAST. Odświeżenie
        zleca `OknoGlowne`, ale odpowiedź przyjdzie dopiero za chwilę —
        przez tę chwilę pod nazwą nowego podmiotu leżałyby środki trwałe
        poprzedniego."""
        self._model.ustaw_wiersze(())
        self._stos.setCurrentWidget(self._tabela)
        #: `_ustaw_zajety(False)` zamiast `_selekcja_zmieniona` —
        # ta pierwsza WOŁA drugą (patrz jej ciało niżej), a dokłada do
        # tego odblokowanie `_przycisk_przyjmij`/`_przycisk_odswiez`.
        # Te dwa są bramkowane WYŁĄCZNIE stanem „zajęty", nie
        # zaznaczeniem — samo `_selekcja_zmieniona` nigdy ich nie
        # dotyka, więc zlecenie w locie w chwili przełączenia zostawiało
        # je wyłączone NA ZAWSZE (zaległa odpowiedź ginie w `przyjmij`
        # niżej, nic już ich nie odblokuje).
        self._ustaw_zajety(False)

    def _eksportuj_ewidencje(self) -> None:
        # Re-eksport na żądanie: ta sama funkcja co `kpir eksportuj srodki-trwale`, bez wpisu w dzienniku.
        self._kontekst.wyslij(
            self._watek,
            _POL_EKSPORT,
            polecenia.eksportuj_srodki_trwale,
            opis="Eksport ewidencji środków trwałych.",
        )

    def _wynik_gotowy(self, id_polecenia: object, wynik: object) -> None:
        # Zapadka na zaległe odpowiedzi — pierwsza instrukcja metody,
        # przed jakimkolwiek wpisem na ekran (patrz `kontekst_powloki.py`).
        if not self._kontekst.przyjmij(id_polecenia):
            return
        if id_polecenia == _POL_LISTA:
            self._model.ustaw_wiersze(wynik)  # type: ignore[arg-type]
            if wynik:
                self._stos.setCurrentWidget(self._tabela)
            else:
                self._pusty_stan.ustaw(
                    STAN_INFORMACJA,
                    "pusty-dokumenty",
                    naglowek="Brak środków trwałych w ewidencji — użyj „Przyjmij "
                    "środek trwały”, żeby dodać pierwszy.",
                )
                self._stos.setCurrentWidget(self._pusty_stan)
        elif id_polecenia == _POL_EKSPORT:
            if wynik is None:
                QMessageBox.information(
                    self,
                    "Nic do eksportu",
                    "Brak środków trwałych w bazie — nic do wyeksportowania.",
                )
            else:
                self._panel_eksportu.ustaw_pliki([str(wynik)])
                plik = opis_pliku(str(wynik), tryb_zdalny=self._watek.tryb_zdalny)
                QMessageBox.information(self, "Eksport zapisany", f"Zapisano plik: {plik}")
        elif id_polecenia == _POL_PLAN:
            self._ustaw_zajety(False)
            wiersz = self._zaznaczony_wiersz()
            if wiersz is not None:
                dialog = PlanOdpisowDialog(wiersz, wynik, parent=self)  # type: ignore[arg-type]
                dialog.exec()
        elif id_polecenia == _POL_LISTA_FAKTUR:
            self._pokaz_dialog_przyjecia(wynik)  # type: ignore[arg-type]
        elif id_polecenia == _POL_LISTA_DO_NIE_SRODEK:
            self._ustaw_zajety(False)
            self._pokaz_dialog_nie_srodek(wynik)  # type: ignore[arg-type]
        elif id_polecenia == _POL_NIE_SRODEK:
            self._ustaw_zajety(False)
            QMessageBox.information(
                self,
                "Zakup oznaczony jako towar",
                "Pozycja skrzynki zamknięta wpisem w dzienniku. Koszt w KPiR bez zmian.",
            )
            self.odswiez()
        elif id_polecenia == _POL_PRZYJMIJ:
            self._ustaw_zajety(False)
            QMessageBox.information(
                self, "Przyjęto do ewidencji", f"Nowy środek trwały: id={wynik}."
            )
            self.odswiez()
        elif id_polecenia == _POL_ZAKSIEGUJ_ODPIS:
            self._ustaw_zajety(False)
            # Wynik toru KPiR nie ma nkup z limitu, więc nie niesie pola `ostrzezenie` (tylko wynik ksiąg je ma).
            ostrzezenie = getattr(wynik, "ostrzezenie", None)
            if ostrzezenie:
                QMessageBox.warning(
                    self, "Zaksięgowano odpis, sprawdź ostrzeżenie", f"{_slad_odpisu(wynik)}\n\n{ostrzezenie}"
                )
            else:
                QMessageBox.information(self, "Zaksięgowano odpis", _slad_odpisu(wynik))
            self.odswiez()
        elif id_polecenia == _POL_STORNUJ_ODPIS:
            self._ustaw_zajety(False)
            QMessageBox.information(self, "Storno odpisu zapisane", f"Storno zapisane. {_slad_odpisu(wynik)}")
            self.odswiez()
        elif id_polecenia == _POL_LISTA_WPISOW_ZBYCIA:
            self._pokaz_dialog_zbycia(wynik)
        elif id_polecenia == _POL_ZBADZ:
            self._ustaw_zajety(False)
            self._pokaz_wynik_zbycia(wynik)  # type: ignore[arg-type]
            self.odswiez()
        elif id_polecenia == _POL_JPK_ST:
            self._ustaw_zajety(False)
            self._pokaz_wynik_jpk_st(wynik)  # type: ignore[arg-type]
            self.odswiez()
        elif id_polecenia == _POL_SAMOCHOD:
            self._ustaw_zajety(False)
            komunikat = "Zapisano rodzaj napędu i emisję CO2. Odpis od samochodu liczy się z tych danych."
            if isinstance(wynik, str):
                # Zdanie z usługi: odpisy zaksięgowane przed napędem, których nadwyżka wymaga dopisania.
                komunikat = f"{komunikat} {wynik}"
            TekstDoOdczytuDialog("Dane samochodu", komunikat, parent=self).exec()
        elif id_polecenia == _POL_NAPRAWA_PODGLAD:
            self._ustaw_zajety(False)
            dialog_naprawy = NaprawaLimituDialog(wynik, parent=self)  # type: ignore[arg-type]
            if dialog_naprawy.exec() == QDialog.DialogCode.Accepted:
                self._zatwierdz_naprawe_limitu(wynik)
        elif id_polecenia == _POL_NAPRAWA_ZATWIERDZ:
            self._ustaw_zajety(False)
            QMessageBox.information(self, "Naprawa limitu zapisana", wynik.tekst)  # type: ignore[attr-defined]
            self.odswiez()
        elif id_polecenia == _POL_ZMIEN_STAWKE:
            self._ustaw_zajety(False)
            QMessageBox.information(
                self,
                "Stawka ustalona",
                "Stawka na wskazany rok zapisana. Odpisy tego roku liczą się z nowej stawki.",
            )
            self.odswiez()

    def _pokaz_naprawe_limitu(self) -> None:
        wiersz = self._zaznaczony_wiersz()
        if wiersz is None:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_NAPRAWA_PODGLAD,
            polecenia.plan_naprawy_limitu_samochodu,
            srodek_trwaly_id=wiersz.id,
        )

    def _zatwierdz_naprawe_limitu(self, plan) -> None:
        # Kod idzie z tego samego podglądu, który użytkownik przeczytał w dialogu.
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_NAPRAWA_ZATWIERDZ,
            polecenia.zatwierdz_naprawe_limitu_samochodu,
            srodek_trwaly_id=plan.srodek_trwaly_id,
            kod=plan.kod,
            opis=f"Naprawa limitu odpisów samochodu (składnik {plan.srodek_trwaly_id}), kod {plan.kod}",
        )

    def _pokaz_wynik_zbycia(self, wynik: WynikZbyciaSkladnika) -> None:
        self._panel_eksportu.ustaw_pliki(wynik.eksport)
        QMessageBox.information(
            self,
            "Składnik zbyty",
            opis_zapisu_zbycia(wynik.zbycie) + " Wyeksportowano: " + self._opis_plikow(wynik.eksport),
        )

    def _pokaz_wynik_jpk_st(self, wynik: tuple[list[Path], str]) -> None:
        eksport, rada = wynik
        self._panel_eksportu.ustaw_pliki(eksport)
        tekst = "Metadane JPK_ST uzupełnione. Wyeksportowano: " + self._opis_plikow(eksport)
        if rada:
            # Rada o odpisach w pełnej kwocie przychodzi z usługi, tak samo jak w CLI i na stronie.
            tekst += "\n\n" + rada
        QMessageBox.information(self, "Metadane zapisane", tekst)

    def _opis_plikow(self, sciezki: list[Path]) -> str:
        return ", ".join(opis_pliku(p, tryb_zdalny=self._watek.tryb_zdalny) for p in sciezki)

    def _blad(self, id_polecenia: object, wyjatek: BaseException) -> None:
        #: `_wynik_gotowy` wyżej ma tę zapadkę, `_blad` jej nie
        # miała — błąd zaległego zlecenia (z podmiotu, który właściciel
        # już opuścił) pokazywałby okno komunikatu opisujące podmiot,
        # który nie jest już na ekranie.
        if not self._kontekst.przyjmij(id_polecenia):
            return
        if id_polecenia in (
            _POL_PLAN,
            _POL_PRZYJMIJ,
            _POL_ZAKSIEGUJ_ODPIS,
            _POL_STORNUJ_ODPIS,
            _POL_LISTA_FAKTUR,
            _POL_NIE_SRODEK,
            _POL_LISTA_DO_NIE_SRODEK,
            _POL_LISTA_WPISOW_ZBYCIA,
            _POL_ZBADZ,
            _POL_JPK_ST,
            _POL_ZMIEN_STAWKE,
            _POL_SAMOCHOD,
            _POL_NAPRAWA_PODGLAD,
            _POL_NAPRAWA_ZATWIERDZ,
        ):
            self._ustaw_zajety(False)
        pokaz_blad_domenowy(self, wyjatek)

    def _ustaw_zajety(self, zajety: bool) -> None:
        wiersz = self._zaznaczony_wiersz()
        wiersz_zaznaczony = wiersz is not None
        self._przycisk_przyjmij.setEnabled(not zajety)
        self._przycisk_plan.setEnabled(not zajety and wiersz_zaznaczony)
        self._przycisk_zaksieguj.setEnabled(not zajety and wiersz_zaznaczony)
        self._przycisk_storno.setEnabled(not zajety and wiersz_zaznaczony)
        self._przycisk_stawka.setEnabled(not zajety and wiersz_zaznaczony)
        self._przycisk_zbadz.setEnabled(
            not zajety and wiersz is not None and wiersz.data_zbycia is None
        )
        self._przycisk_jpk_st.setEnabled(not zajety and wiersz_zaznaczony)
        self._przycisk_samochod.setEnabled(not zajety and wiersz_zaznaczony)
        self._przycisk_naprawa.setEnabled(not zajety and wiersz_zaznaczony)
        self._przycisk_odswiez.setEnabled(not zajety)
        # `_podmiot_zmieniony` woła `_ustaw_zajety(False)`
        # wprost (patrz wyżej) — zasłona schodzi tą samą drogą, bez
        # osobnego wywołania, więc innych ekranów (zasłona
        # zawieszona po zmianie podmiotu) tu się nie powtarza.
        if zajety:
            self._zaslona.pokaz("Wczytywanie danych…")
        else:
            self._zaslona.ukryj()

    def _przyjmij_srodek(self) -> None:
        # Dwa kroki: najpierw lista faktur z wątku roboczego, dopiero potem
        # dialog (ekran nie czyta bazy sam, reguła wątku).
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_LISTA_FAKTUR,
            polecenia.faktury_zakupu_do_przyjecia_srodka,
        )

    def _oznacz_nie_srodek(self) -> None:
        # Lista zakupów oznaczonych jako środek, bez decyzji, z wątku.
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_LISTA_DO_NIE_SRODEK,
            polecenia.faktury_zakupu_do_przyjecia_srodka,
        )

    def _pokaz_dialog_nie_srodek(self, faktury: list[tuple[int, str]]) -> None:
        if not faktury:
            QMessageBox.information(
                self,
                "Brak zakupów do oznaczenia",
                "Nie ma zakupu oznaczonego jako środek, który czeka na decyzję.",
            )
            return
        dialog = ZakupNieSrodekDialog(faktury, parent=self)
        if dialog.exec() != ZakupNieSrodekDialog.DialogCode.Accepted:
            return
        if dialog.faktura_zakupu_id() is None or not dialog.uzasadnienie():
            QMessageBox.warning(self, "Brak danych", "Wybierz zakup i podaj uzasadnienie.")
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_NIE_SRODEK,
            polecenia.oznacz_zakup_jako_nie_srodek,
            opis=f"Zakup nie jest środkiem trwałym: faktura {dialog.faktura_zakupu_id()}",
            faktura_zakupu_id=dialog.faktura_zakupu_id(),
            uzasadnienie=dialog.uzasadnienie(),
        )

    def _pokaz_dialog_przyjecia(self, faktury: list[tuple[int, str]]) -> None:
        self._ustaw_zajety(False)
        dialog = PrzyjmijSrodekDialog(parent=self, faktury_zakupu=faktury, tor_jdg=not prowadzi_ksiegi_handlowe(self._cfg))
        if dialog.exec() != PrzyjmijSrodekDialog.DialogCode.Accepted:
            return
        if not dialog.nazwa():
            QMessageBox.warning(self, "Brak danych", "Podaj nazwę środka trwałego.")
            return
        if not dialog.kst():
            QMessageBox.warning(self, "Brak danych", "Podaj symbol KŚT.")
            return
        try:
            wartosc = dialog.wartosc_poczatkowa()
            stawka = dialog.stawka_amortyzacji_roczna()
            odpisy_przed = dialog.odpisy_przed_programem()
        except NieprawidloweDaneError as e:
            QMessageBox.warning(self, "Nieprawidłowa wartość", str(e))
            return

        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_PRZYJMIJ,
            polecenia.przyjmij_srodek_trwaly,
            opis=f"Przyjęcie środka trwałego: {dialog.nazwa()}",
            nazwa=dialog.nazwa(),
            kst=dialog.kst(),
            data_przyjecia=dialog.data_przyjecia(),
            wartosc_poczatkowa=wartosc,
            stawka_amortyzacji_roczna=stawka,
            rodzaj_stawki=dialog.rodzaj_stawki(),
            rodzaj_skladnika=dialog.rodzaj_skladnika(),
            rodzaj_wnip=dialog.rodzaj_wnip(),
            faktura_zakupu_id=dialog.faktura_zakupu_id(),
            metoda=dialog.metoda(),
            kategoria_samochodu=dialog.kategoria_samochodu(),
            uzywany=dialog.uzywany(),
            uprawnienie_jednorazowe=dialog.uprawnienie_jednorazowe(),
            potwierdzam_niemieszkalny=dialog.potwierdzam_niemieszkalny(),
            potwierdzam_placowke=dialog.potwierdzam_placowke(),
            odpisy_przed_programem=odpisy_przed,
            odpisy_przed_programem_do=dialog.odpisy_przed_programem_do(),
            odpisy_przed_programem_zaliczone=dialog.odpisy_przed_programem_zaliczone(),
        )

    def _otworz_wyposazenie(self) -> None:
        dialog = WyposazenieDialog(self._cfg, self._watek, parent=self)
        dialog.exec()
        dialog.deleteLater()

    def _pokaz_plan(self) -> None:
        wiersz = self._zaznaczony_wiersz()
        if wiersz is None:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek, _POL_PLAN, polecenia.pobierz_plan_odpisow, wiersz.id
        )

    def _zaksieguj_odpis(self) -> None:
        wiersz = self._zaznaczony_wiersz()
        if wiersz is None:
            return
        dialog = ZaksiegujOdpisDialog(wiersz, parent=self)
        if dialog.exec() != ZaksiegujOdpisDialog.DialogCode.Accepted:
            return
        if not dialog.miesiac():
            QMessageBox.warning(self, "Brak danych", "Podaj miesiąc (RRRR-MM).")
            return

        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_ZAKSIEGUJ_ODPIS,
            polecenia.zaksieguj_odpis,
            wiersz.id,
            dialog.miesiac(),
            opis=(
                f"Zaksięgowanie odpisu amortyzacyjnego środka (id {wiersz.id}) "
                f"za {dialog.miesiac()}"
            ),
        )

    def _stornuj_odpis(self) -> None:
        wiersz = self._zaznaczony_wiersz()
        if wiersz is None:
            return
        miesiac, ok = QInputDialog.getText(self, "Storno odpisu", "Miesiąc odpisu do storna (RRRR-MM)")
        if not ok:
            return
        miesiac = miesiac.strip()
        if not miesiac:
            QMessageBox.warning(self, "Brak danych", "Podaj miesiąc (RRRR-MM).")
            return

        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_STORNUJ_ODPIS,
            polecenia.stornuj_odpis,
            wiersz.id,
            miesiac,
            opis=f"Storno odpisu amortyzacyjnego środka (id {wiersz.id}) za {miesiac}",
        )

    def _ustaw_dane_samochodu(self) -> None:
        wiersz = self._zaznaczony_wiersz()
        if wiersz is None:
            return
        naped, ok = QInputDialog.getItem(
            self,
            "Dane samochodu",
            "Rodzaj napędu (samochód osobowy, KŚT 741 albo 745)",
            ["spalinowy", "elektryczny", "wodorowy"],
            0,
            False,
        )
        if not ok:
            return
        co2 = ""
        if naped == "spalinowy":
            co2, ok = QInputDialog.getText(
                self, "Dane samochodu", "Emisja CO2 silnika w g/km (pusta odmawia odpisu)"
            )
            if not ok:
                return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_SAMOCHOD,
            polecenia.ustaw_dane_samochodu,
            srodek_trwaly_id=wiersz.id,
            emisja_co2_tekst=co2,
            naped=naped,
            opis=f"Dane samochodu środka (id {wiersz.id}): {naped}",
        )

    def _zmien_stawke(self) -> None:
        wiersz = self._zaznaczony_wiersz()
        if wiersz is None:
            return
        dialog = ZmienStawkeDialog(wiersz, parent=self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        try:
            rok = dialog.rok()
            stawka = parsuj_procent(dialog.stawka())
        except NieprawidloweDaneError as e:
            QMessageBox.warning(self, "Nieprawidłowa wartość", str(e))
            return

        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_ZMIEN_STAWKE,
            polecenia.zmien_stawke_roku,
            wiersz.id,
            rok,
            stawka,
            podstawa=dialog.podstawa(),
            opis=f"Zmiana stawki amortyzacyjnej składnika (id {wiersz.id}) na {rok} rok",
        )

    def _zbadz_skladnik(self) -> None:
        wiersz = self._zaznaczony_wiersz()
        if wiersz is None or wiersz.data_zbycia is not None:
            return
        # Dwa kroki, jak przy przyjęciu: najpierw wpisy faktur z wątku, potem dialog.
        self._wiersz_zbycia = wiersz
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_LISTA_WPISOW_ZBYCIA,
            polecenia.pobierz_wpisy_faktur_do_zbycia,
        )

    def _pokaz_dialog_zbycia(self, wpisy_faktur) -> None:
        wiersz = self._wiersz_zbycia
        self._ustaw_zajety(False)
        if wiersz is None:
            return
        dialog = ZbadzSkladnikDialog(wiersz, wpisy_faktur, parent=self)
        if dialog.exec() != ZbadzSkladnikDialog.DialogCode.Accepted:
            return
        if not dialog.przyczyna():
            QMessageBox.warning(self, "Brak danych", "Wybierz przyczynę zbycia.")
            return
        if not dialog.dokument():
            QMessageBox.warning(self, "Brak danych", "Podaj dokument zbycia.")
            return
        try:
            przychod = dialog.przychod()
        except NieprawidloweDaneError as e:
            QMessageBox.warning(self, "Nieprawidłowa wartość", str(e))
            return

        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_ZBADZ,
            polecenia.zbadz_skladnik,
            wiersz.id,
            data_zbycia=dialog.data_zbycia(),
            przyczyna=dialog.przyczyna(),
            dokument=dialog.dokument(),
            przychod=przychod,
            przychod_z_kpir_wpisu_id=dialog.wpis_kpir_id(),
            powod_innego=dialog.powod_innego(),
            ubezpieczony_dobrowolnie=dialog.ubezpieczony_dobrowolnie(),
            opis=f"Zbycie składnika majątku (id {wiersz.id}): {wiersz.nazwa}.",
        )

    def _uzupelnij_jpk_st(self) -> None:
        wiersz = self._zaznaczony_wiersz()
        if wiersz is None:
            return
        dialog = UzupelnijDaneJpkStDialog(
            wiersz, parent=self, tor_jdg=not prowadzi_ksiegi_handlowe(self._cfg)
        )
        if dialog.exec() != UzupelnijDaneJpkStDialog.DialogCode.Accepted:
            return

        rodzaj = dialog.rodzaj_skladnika()
        sposob = dialog.sposob_nabycia()
        dokument = dialog.dokument_przyjecia() or None
        tekst_daty = dialog.data_nabycia_tekst()
        data_nabycia: date | None = None
        if tekst_daty:
            try:
                data_nabycia = date.fromisoformat(tekst_daty)
            except ValueError:
                QMessageBox.warning(
                    self, "Nieprawidłowa data", "Data nabycia musi być w formacie RRRR-MM-DD."
                )
                return

        try:
            wydatki = parsuj_kwote(dialog.wydatki_nabycia_tekst()) if dialog.wydatki_nabycia_tekst() else None
        except NieprawidloweDaneError as e:
            QMessageBox.warning(self, "Nieprawidłowa wartość", str(e))
            return

        try:
            odpisy_przed = dialog.odpisy_przed_programem()
        except NieprawidloweDaneError as e:
            QMessageBox.warning(self, "Nieprawidłowa wartość", str(e))
            return
        odpisy_przed_do = dialog.odpisy_przed_programem_do()
        try:
            zaliczone = dialog.odpisy_przed_programem_zaliczone()
        except NieprawidloweDaneError as e:
            QMessageBox.warning(self, "Nieprawidłowa wartość", str(e))
            return
        kategoria = dialog.kategoria_samochodu()
        placowka = dialog.potwierdzam_placowke()
        if (
            rodzaj is None
            and sposob is None
            and dokument is None
            and data_nabycia is None
            and wydatki is None
            and kategoria is None
            and not placowka
            and odpisy_przed is None
            and odpisy_przed_do is None
            and zaliczone is None
        ):
            QMessageBox.warning(
                self, "Brak danych", "Wypełnij choć jedno pole do uzupełnienia."
            )
            return

        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_JPK_ST,
            polecenia.uzupelnij_dane_jpk_st,
            wiersz.id,
            date.today().year,
            rodzaj_skladnika=rodzaj,
            data_nabycia=data_nabycia,
            sposob_nabycia=sposob,
            dokument_przyjecia=dokument,
            wydatki_nabycia=wydatki,
            kategoria_samochodu=kategoria,
            potwierdzam_placowke=placowka,
            odpisy_przed_programem=odpisy_przed,
            odpisy_przed_programem_do=odpisy_przed_do,
            odpisy_przed_programem_zaliczone=zaliczone,
            opis=f"Uzupełnienie kartoteki środka (id {wiersz.id}): {wiersz.nazwa}.",
        )
