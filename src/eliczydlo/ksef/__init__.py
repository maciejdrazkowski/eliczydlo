"""ksef: moduł domenowy.

 `auth` (uwierzytelnienie XAdES-BES -> token sesyjny) i `pull`
(odbiór faktur zakupowych, idempotentny, z kwarantanną XSD). Zależy od
`core` i `dokumenty` — obie są wspólnymi warstwami fundamentowymi bez
własnej zależności od domeny (`dokumenty/model.py` nie importuje
niczego z `eliczydlo`; `kpir` i `faktury` zależą od niej tak samo jak
`ksef`) — nigdy od `kpir`/`jpk` (kierunek: KSeF -> KPIR, przez
`uslugi/`; egzekwowane przez `test_architektura.py::
test_regula_5_ksef_nie_zalezy_od_kpir_ani_jpk`)."""
