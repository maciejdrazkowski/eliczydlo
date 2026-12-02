"""Słownik Klasyfikacji Środków Trwałych — nazwy grup jednocyfrowych.

Karta składnika majątku (ekran 19) pokazuje przy symbolu KŚT nazwę
grupy: `741-2` → „Środki transportu". W repozytorium nie było żadnego
słownika KŚT, więc symbol dało się wyłącznie wyświetlić, nigdy
rozwinąć.

To jest MODUŁ SŁOWNIKA, a nie tabela, i to jest decyzja. Grup jest
dziesięć, ich nazwy zmieniają się wyłącznie razem z rozporządzeniem, a
program niczego do nich nie dopisuje. Tabela w bazie kosztowałaby
migrację, zasianie i pytanie „co, jeśli ktoś wiersz skasuje", nie dając
w zamian niczego — inaczej niż `podatki/rejestr_regul.py`, gdzie treść
przepisu ma datę obowiązywania i bywa różna dla dwóch okresów tej samej
księgi.

Źródło: rozporządzenie Rady Ministrów z dnia 3 października 2016 r. w
sprawie Klasyfikacji Środków Trwałych (KŚT) — Dz.U. 2016 poz. 1864,
załącznik, podział na grupy 0–9.

Moduł NIE zna podgrup ani rodzajów (drugi i trzeci znak symbolu).
Rozwinięcie samej grupy jest tym, czego żąda kontrakt ekranu; pełny
wykaz to kilkaset pozycji, których program nie ma po co znać, dopóki
nikt o nie nie pyta.

Modul nie jest też walidatorem: nie orzeka, czy symbol istnieje w
klasyfikacji. Sprawdza wyłącznie, czy da się z niego odczytać grupę, i
przy odpowiedzi odmownej zwraca `None`, żeby wołający pokazał brak, a
nie zgadniętą nazwę.
"""

from __future__ import annotations

#: Grupy KŚT 2016 wraz z pełnym brzmieniem nazw z załącznika do
#: rozporządzenia. Nazwy są długie i takie zostają — skracanie ich
#: („Budynki") gubi to, co w nich rozstrzyga o przypisaniu składnika.
GRUPY: dict[str, str] = {
    "0": "Grunty",
    "1": (
        "Budynki i lokale oraz spółdzielcze prawo do lokalu użytkowego "
        "i spółdzielcze własnościowe prawo do lokalu mieszkalnego"
    ),
    "2": "Obiekty inżynierii lądowej i wodnej",
    "3": "Kotły i maszyny energetyczne",
    "4": "Maszyny, urządzenia i aparaty ogólnego zastosowania",
    "5": "Maszyny, urządzenia i aparaty specjalistyczne",
    "6": "Urządzenia techniczne",
    "7": "Środki transportu",
    "8": (
        "Narzędzia, przyrządy, ruchomości i wyposażenie, "
        "gdzie indziej niesklasyfikowane"
    ),
    "9": "Inwentarz żywy",
}


def nazwa_grupy(kst: str) -> str | None:
    """Nazwa grupy KŚT dla symbolu, albo `None`, gdy jej nie da się ustalić.

    Grupę niesie PIERWSZY ZNAK symbolu — `741-2`, `741`, `7` i `07`
    wskazują na tę samą grupę 7. Reszta symbolu (podgrupa, rodzaj,
    ewentualny sufiks po myślniku) jest tu bez znaczenia.

    `None` zwracane jest wtedy, gdy pierwszym znakiem nie jest cyfra —
    czyli dla symbolu pustego, dla białych znaków i dla wartości
    niematerialnych i prawnych, które KŚT-u nie mają w ogóle
    (`srodek_trwaly.rodzaj_skladnika = 'wnip'`, migracja 0022). Wołający
    pokazuje wtedy brak nazwy, a nie nazwę zastępczą: „Środki transportu"
    postawione przy licencji na oprogramowanie byłoby zdaniem
    nieprawdziwym w ewidencji, którą się kontroluje.
    """
    oczyszczony = kst.strip()
    if not oczyszczony:
        return None
    return GRUPY.get(oczyszczony[0])
