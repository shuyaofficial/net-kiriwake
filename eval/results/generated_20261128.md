# 生成器の取り置き seed 20261128（2026-11-27 13:41）

1位で当たり **10/12**、上位3つ **10/12**

| 筋書き | 資料の形 | 列名 | ポート名 | 1位 | 上位3 | 1位に出た調査 | 読めた端末・ポート |
|---|---|---|---|---|---|---|---|
| case00_access_vlan | tsv_split | SW名・ポート・接続端末・タイプ・VLAN ID・メモ・用途・サブネット・ゲートウェイ・ホスト・アドレス | full | ○ | ○ | mts-acc-01 gi0/1 L2 設計と設定の食い違い: mts-acc-01 gi0/1 | 5・19 |
| case01_trunk_vlan | one_md | 収容機器・IF・接続端末・種別・VID・備考・用途・NW・デフォルトGW・端末・IP | gig | ○ | ○ | oym-core-01 gi1/1 L2 設定同士の食い違い: oym-core-01 gi1/1 | 5・19 |
| case02_svi_shut | 設定だけ | - | - | ○ | ○ | ngt-core-01 vlan350 L3 設定の異常: ngt-core-01 vlan350 | 5・11 |
| case03_uplink_shut | md_split | 収容SW・I/F・接続機器・タイプ・所属VLAN・備考・用途・サブネット・ゲートウェイ・ホスト・アドレス | gi | ○ | ○ | ngo-acc-01 gi0/24 L1 設計と設定の食い違い: ngo-acc-01 gi0/24 | 5・19 |
| case04_default_route | md_split | 装置・IF名・接続先・モード・VLAN・備考・区分・ネットワーク・GW・ホスト・IP | gig | ○ | ○ | mts-core-01  L3 設計と設定の食い違い: mts-core-01  | 5・19 |
| case05_moved_design_only | md_split | 装置・ポート・接続端末・ポート区分・VID・用途・名前・セグメント・GW・ホスト・アドレス | gi | ○ | ○ | tkm-acc-01 gi0/1 L2 tkm-acc-01 gi0/1 の所属 VLAN が 10 | 4・8 |
| case06_access_vlan | tsv_split | ホスト名・IF名・つなぐ相手・ポート区分・VLAN-No・用途・部署・セグメント・ゲートウェイ・端末名・アドレス | g | × | × | mts-acc-01 g0/1 L2 mts-acc-01 g0/1 の所属 VLAN が 230 | 5・19 |
| case07_trunk_vlan | csv_split | 収容機器・ポート番号・接続機器・ポート区分・VID・備考・用途・セグメント・ゲートウェイ・PC名・アドレス | gi | ○ | ○ | ngt-core-01 gi1/1 L2 設定同士の食い違い: ngt-core-01 gi1/1 | 5・19 |
| case08_svi_shut | 設定だけ | - | - | ○ | ○ | hrs-core-01 vlan490 L3 設定の異常: hrs-core-01 vlan490 | 5・11 |
| case09_uplink_shut | one_md | 機器・ポート・相手先・モード・所属VLAN・備考・用途・サブネット・GW・PC名・IP | full | ○ | ○ | mts-acc-01 gi0/24 L1 設計と設定の食い違い: mts-acc-01 gi0/24 | 5・19 |
| case10_default_route | one_md | スイッチ・I/F・相手先・ポート区分・所属VLAN・用途・区分・サブネット・GW・PC名・IPアドレス | gi | ○ | ○ | mts-core-01  L3 設計と設定の食い違い: mts-core-01  | 5・19 |
| case11_moved_design_only | tsv_split | SW名・IF・接続先・タイプ・VLAN-No・用途・名前・NW・デフォルトGW・PC名・アドレス | full | × | × |   L0 資料から場所を決められなかった。まずこれを教えてください | 4・0 |
