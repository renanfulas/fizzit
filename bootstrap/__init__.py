"""Ponto de montagem do Fizzit.

Único lugar que importa core, conectores, packs e aprendizado ao mesmo tempo. Lê a configuração
do tenant e entrega ao core as implementações escolhidas (pack, conectores por capacidade, flags),
pelas fábricas `build_*`. O core nunca importa conector nem pack: recebe o que o bootstrap montou.

Packs e conectores são descobertos pelos entry points `fizzit.packs` e `fizzit.connectors`
(ADR-17), o que permite instalar plugins publicados fora deste repositório. Na versão hospedada,
só carrega os da lista fechada, revisados e assinados (ADR-23).
"""
