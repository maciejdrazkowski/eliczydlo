"""Twardy stop: art. 9a ust. 3 ustawy o PIT (liniowy) i art. 8 ust. 2 ustawy o ryczałcie (ryczałt).

Podatnik traci prawo do podatku liniowego za CAŁY rok podatkowy (wstecz),
jeżeli uzyska z działalności przychód ze świadczenia usług na rzecz
obecnego lub byłego pracodawcy, odpowiadających czynnościom wykonywanym
w ramach stosunku pracy w tym samym roku podatkowym.

Przy ryczałcie utrata następuje od dnia uzyskania przychodu do końca roku
(art. 8 ust. 2 pkt 1 i 2 ustawy o zryczałtowanym podatku dochodowym), także
gdy te czynności były wykonywane na etacie w roku poprzednim. Komunikat
wymienia obie formy.

Program liczy składki tylko przy zbiegu tytułów, czyli u przedsiębiorcy z
umową o pracę (docs/FUNKCJE.md, sekcja „Co robi”), więc to ryzyko jest realne. Ta funkcja NIE ocenia, czy zakres usług pokrywa się
z obowiązkami pracowniczymi (to jest osąd merytoryczny — punkt 6
planu: program waliduje spójność, nie zastępuje osądu) — sprawdza tylko,
czy kontrahent jest na liście rozpoznanych pracodawców, i jeśli tak,
wymusza jawne, świadome potwierdzenie przed zaksięgowaniem. Brak
potwierdzenia = twardy stop (wyjątek), nie ciche przejście.

UMIEJSCOWIENIE W `core`, nie w `podatki` ani `kpir` — świadoma decyzja:
ten stop musi zablokować zapis w co najmniej dwóch miejscach: `kpir`
i przyszłe `faktury`.
Architektura zabrania `kpir` zależeć od
`podatki` (kierunek jest odwrotny: podatki -> kpir, odczyt) ORAZ zabrania
`faktury` zależeć od `kpir`. `core` jest jedynym węzłem grafu zależności,
od którego oba mogą zależeć bez ograniczeń — a funkcja jest czystym
predykatem bez efektów ubocznych (bez DB, bez importu modułów
domenowych), więc mieści się w kontrakcie `core`: "NIE wolno mu zależeć
od niczego domenowego" (sama nie zależy od niczego domenowego; to inne
moduły domenowe zależą od niej, co jest zgodne z grafem).
"""

from __future__ import annotations

from eliczydlo.bledy import PodatkiError


def czy_pracodawca(nip_kontrahenta: str, nip_pracodawcow: list[str]) -> bool:
    """Porównanie NIP-ów: znormalizowane (bez spacji/myślników), żeby
    drobna różnica formatowania nie ukryła trafienia."""
    normalizowany = _normalizuj_nip(nip_kontrahenta)
    lista_znormalizowana = {_normalizuj_nip(n) for n in nip_pracodawcow}
    return normalizowany in lista_znormalizowana


def sprawdz(
    nip_kontrahenta: str,
    nip_pracodawcow: list[str],
    *,
    potwierdzono: bool = False,
) -> None:
    """Twardy stop przy wystawianiu/księgowaniu faktury sprzedaży.

    Wywołujący (moduł `faktury` przy wystawianiu, moduł `kpir` przy
    księgowaniu) MUSI wywołać tę funkcję przed zapisem, przekazując NIP
    kontrahenta z faktury sprzedaży. Jeśli NIP jest na liście
    pracodawców, a `potwierdzono=False` — podnosi wyjątek i blokuje
    zapis. `potwierdzono=True` przechodzi, ale wywołujący MUSI to
    potwierdzenie odnotować w dzienniku zdarzeń (nie ta funkcja — nie ma
    dostępu do połączenia z bazą, żeby zostać czystą funkcją bez
    efektów ubocznych).

    Pusta `nip_pracodawcow` (NIP pracodawcy jeszcze nieustalony,
    config.toml [podatki] nip_pracodawcow = []) oznacza, że żaden NIP
    nie jest jeszcze rozpoznany — funkcja przepuszcza wszystko, ale to
    jest świadomy, udokumentowany placeholder, nie wyłączenie stopu.
    """
    if czy_pracodawca(nip_kontrahenta, nip_pracodawcow) and not potwierdzono:
        raise PodatkiError(
            f"Kontrahent NIP={nip_kontrahenta} jest na liście obecnych/byłych "
            "pracodawców właściciela. Art. 9a ust. 3 ustawy o PIT: przychód "
            "ze świadczenia usług na rzecz obecnego lub byłego pracodawcy, "
            "pokrywających się z czynnościami z umowy o pracę, odbiera "
            "prawo do podatku liniowego za CAŁY rok podatkowy, wstecz. "
            "Przy ryczałcie (art. 8 ust. 2 pkt 1 i 2 ustawy o zryczałtowanym "
            "podatku dochodowym), dotyczącym usług i sprzedaży towarów oraz wyrobów, "
            "utrata następuje od dnia uzyskania przychodu "
            "do końca roku, także gdy te czynności były wykonywane na etacie "
            "w roku poprzednim. "
            "Sprawdź, czy zakres usług pokrywa się z obowiązkami "
            "pracowniczymi. Jeśli NIE — potwierdź świadomie, że zakres się "
            "nie pokrywa, żeby zaksięgować mimo to; potwierdzenie zostanie "
            "odnotowane w dzienniku zdarzeń.", kod="podatki.ryzyko_utraty_liniowego")


def _normalizuj_nip(nip: str) -> str:
    return "".join(ch for ch in nip if ch.isdigit())
