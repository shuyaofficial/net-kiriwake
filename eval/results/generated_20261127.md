# 生成器の取り置き seed 20261127（2026-11-27 13:41）

1位で当たり **11/12**、上位3つ **12/12**

| 筋書き | 資料の形 | 列名 | ポート名 | 1位 | 上位3 | 1位に出た調査 | 読めた端末・ポート |
|---|---|---|---|---|---|---|---|
| case00_access_vlan | 設定だけ | - | - | × | ○ | fuk-acc-01 gi0/24 L2 fuk-acc-01 gi0/24 のトランクに VLAN  | 5・11 |
| case01_trunk_vlan | csv_split | ホスト名・ポート・接続先・タイプ・VID・備考・用途・NW・ゲートウェイ・ホスト・アドレス | g | ○ | ○ | hrs-core-01 gi1/1 L2 設定同士の食い違い: hrs-core-01 gi1/1 | 5・19 |
| case02_svi_shut | one_md | スイッチ・インターフェース・接続端末・モード・所属VLAN・備考・名前・ネットワーク・GW・ホスト・IPアドレス | gig | ○ | ○ | mts-core-01 vlan430 L3 設定の異常: mts-core-01 vlan430 | 5・19 |
| case03_uplink_shut | tsv_split | SW名・ポート・接続端末・ポート区分・VLAN・用途・名前・セグメント・ゲートウェイ・ホスト・アドレス | gig | ○ | ○ | mts-acc-01 gi0/24 L1 設定の異常: mts-acc-01 gi0/24 | 5・19 |
| case04_default_route | md_split | 装置・ポート・つなぐ相手・ポート区分・VLAN ID・備考・用途・セグメント・デフォルトGW・PC名・IPアドレス | full | ○ | ○ | oym-core-01  L3 設計と設定の食い違い: oym-core-01  | 5・19 |
| case05_moved_design_only | md_split | 収容機器・ポート番号・接続先・タイプ・VLAN ID・備考・用途・サブネット・GW・端末・アドレス | gi | ○ | ○ | ngo-acc-01 gi0/1 L2 ngo-acc-01 gi0/1 の所属 VLAN が 42 | 4・8 |
| case06_access_vlan | md_split | スイッチ・ポート・接続機器・モード・所属VLAN・メモ・部署・サブネット・ゲートウェイ・端末名・アドレス | full | ○ | ○ | fuk-acc-01 gi0/1 L2 設計と設定の食い違い: fuk-acc-01 gi0/1 | 5・19 |
| case07_trunk_vlan | one_md | 装置・IF名・接続先・種別・VLAN ID・メモ・用途・サブネット・GW・ホスト・IP | g | ○ | ○ | hrs-core-01 gi1/1 L2 設定同士の食い違い: hrs-core-01 gi1/1 | 5・19 |
| case08_svi_shut | 設定だけ | - | - | ○ | ○ | sdj-core-01 vlan410 L3 設定の異常: sdj-core-01 vlan410 | 5・11 |
| case09_uplink_shut | 設定だけ | - | - | ○ | ○ | ngt-acc-01 gi0/24 L1 設定の異常: ngt-acc-01 gi0/24 | 5・11 |
| case10_default_route | csv_split | ホスト名・I/F・接続先・種別・所属VLAN・備考・区分・NW・GW・端末名・アドレス | gi | ○ | ○ | kbe-core-01  L3 設計と設定の食い違い: kbe-core-01  | 5・19 |
| case11_moved_design_only | md_split | ホスト名・ポート・接続機器・種別・所属VLAN・用途・名前・ネットワーク・デフォルトGW・ホスト・IPアドレス | full | ○ | ○ | oym-acc-01 gi0/1 L2 oym-acc-01 gi0/1 の所属 VLAN が 46 | 4・8 |
