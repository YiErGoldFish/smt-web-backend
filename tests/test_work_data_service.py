"""
work_data_service 归一与聚合的离线单元测试
==========================================
不连接数据库：用构造行验证四张表的字段归一、班次展开、KPI/趋势/多维汇总。
真实 SQL Server 上的联调需在应用服务器执行。
"""
from datetime import date

from app.services import work_data_service as wd


def _row(**kwargs):
    base = dict(
        day=date(2026, 11, 25),
        shift="day",
        process="ICT",
        area="BMW区",
        line="AZV-AA05",
        station="S1",
        model="M1",
        jig="",
        total=100,
        ok=98,
        ng=2,
        fp=None,
    )
    base.update(kwargs)
    return wd.WorkRow(**base)


def test_parse_work_date_supports_three_formats():
    assert wd.parse_work_date("20261125") == date(2026, 11, 25)
    assert wd.parse_work_date("2026-11-25  ") == date(2026, 11, 25)
    assert wd.parse_work_date("2026/11/25") == date(2026, 11, 25)
    assert wd.parse_work_date("") is None
    assert wd.parse_work_date(None) is None


def test_norm_line_variants():
    assert wd.norm_line("AA05") == "AZV-AA05"
    assert wd.norm_line("azv-aa05") == "AZV-AA05"
    assert wd.norm_line("PCBA/AA05") == "AZV-AA05"
    assert wd.norm_line("GM-01") == "GM-01"
    assert wd._ict_line("AZV-ICT-AA05") == "AZV-AA05"
    assert wd._ict_line("GM-CICT011C") == "GM-01"
    assert wd._ict_line("GM-CICT061C") == "GM-06"


def test_normalize_four_sources():
    ict = [
        dict(
            workdate="20261125  ",
            station="AZV-ICT-AA05",
            model="M1",
            stattype="BWM区",
            nwhite=10,
            okwhite=9,
            ngwhite=1,
            nblack=0,
            okblack=0,
            ngblack=0,
        )
    ]
    bmw = [
        dict(
            workdate="2026-11-25",
            line="AA05",
            station="BURN",
            equipment_no="1",
            model="M2",
            nwhite=10,
            okwhite=9,
            okwhite1=8,
            ngwhite=1,
            nblack=None,
            okblack=None,
            okblack1=None,
            ngblack=None,
        )
    ]
    ft = [
        dict(
            workdate="2026/11/25",
            stationline="AZV-AA05",
            stationname="FT-AA05-01   ",
            stationip="10.0.0.1",
            jignumber="JIG-001  ",
            model="M1",
            nwhite=10,
            okwhite=9,
            ngwhite=1,
            nblack=None,
            okblack=None,
            ngblack=None,
        )
    ]
    gm = [
        dict(
            workdate="2026-11-25",
            stationline="GM-01",
            stationname="GM-ASM-01                    ",
            workclass="NIGHT",
            oknum=9,
            ngnum=1,
            model="G1",
        )
    ]

    rows = wd.normalize(ict, bmw, ft, gm)
    by_process = {r.process: r for r in rows}
    assert set(by_process) == {"ICT", "BURN", "FT", "GM"}

    ict_row = by_process["ICT"]
    assert ict_row.line == "AZV-AA05"
    assert ict_row.area == "BMW区"
    assert ict_row.shift == "day"
    assert ict_row.total == 10 and ict_row.ok == 9 and ict_row.ng == 1
    assert ict_row.fp is None

    burn = by_process["BURN"]
    assert burn.station == "BURN#1"
    assert burn.area == "BMW区"
    assert burn.fp == 8

    ft_row = by_process["FT"]
    assert ft_row.station == "FT-AA05-01"
    assert ft_row.jig == "JIG-001"
    assert ft_row.fp is None

    gm_row = by_process["GM"]
    assert gm_row.shift == "night"
    assert gm_row.line == "GM-01"
    assert gm_row.area == "GM区"
    assert gm_row.station == "GM-ASM-01"
    assert gm_row.total == 10 and gm_row.ok == 9


def test_ict_area_falls_back_to_line_prefix():
    rows = wd.normalize(
        [
            dict(
                workdate="20261125",
                station="AZV-ICT-AA05",
                model="M1",
                stattype="",
                nwhite=5,
                okwhite=5,
                ngwhite=0,
                nblack=0,
                okblack=0,
                ngblack=0,
            )
        ],
        [],
        [],
        [],
    )
    assert rows[0].area == "BMW区"


def test_build_dashboard_kpi_pivot_trend():
    today = [
        _row(process="ICT", station="S1", total=100, ok=98, ng=2),
        _row(shift="night", process="BURN", station="BURN#1", total=100, ok=99, ng=1, fp=98),
    ]
    prev = [
        _row(day=date(2026, 11, 24), process="ICT", station="S1", total=100, ok=97, ng=3),
        _row(
            day=date(2026, 11, 24),
            shift="night",
            process="BURN",
            station="BURN#1",
            total=100,
            ok=98,
            ng=2,
            fp=97,
        ),
    ]

    data = wd.build_dashboard(today + prev, date(2026, 11, 25), days=2)

    kpi = data["kpi"]
    assert kpi["total"] == 200
    assert kpi["ok"] == 197
    assert kpi["rate"] == 98.5
    assert kpi["ng"] == 3
    assert kpi["fpRate"] == 98.0
    assert kpi["prevRate"] == 97.5
    assert kpi["targetRate"] == 98.75
    assert kpi["stationCount"] == 2
    assert kpi["belowTarget"] == 1
    assert kpi["stationMetRate"] == 50.0
    assert data["hasData"] is True

    line_rows = data["pivots"]["line"]
    assert len(line_rows) == 1
    assert line_rows[0]["key"] == "AZV-AA05"
    assert line_rows[0]["rate"] == 98.5
    assert line_rows[0]["prevRate"] == 97.5
    assert line_rows[0]["fpRate"] is None

    trend = data["trend"]
    assert trend["dates"] == ["11-24", "11-25"]
    assert trend["day"] == [97.0, 98.0]
    assert trend["night"] == [98.0, 99.0]
    assert trend["target"] == 98.75


def test_build_dashboard_empty_scope():
    data = wd.build_dashboard([], date(2026, 11, 25), days=3)
    assert data["hasData"] is False
    assert data["kpi"]["total"] == 0
    assert data["kpi"]["fpRate"] is None
    assert data["pivots"]["station"] == []
    assert data["trend"]["day"] == [None, None, None]


def test_build_filters():
    rows = [
        _row(process="ICT"),
        _row(process="FT", station="FT-AA05-01", jig="JIG-001"),
        _row(process="GM", line="GM-01", area="GM区", station="GM-ASM-01"),
    ]
    data = wd.build_filters(rows)
    assert data["areas"] == ["GM区", "BMW区"]
    assert data["processes"] == ["ICT", "FT", "GM"]
    assert data["jigs"] == ["JIG-001"]
    lines = {item["line"]: item for item in data["lines"]}
    assert lines["AZV-AA05"]["processes"] == ["ICT", "FT"]
    assert lines["GM-01"]["area"] == "GM区"