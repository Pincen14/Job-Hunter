import pytest

from app.email_split import job_url, split_email

ALERT = """
<html><head><title>x</title><style>.a{color:red}</style></head><body>
<p>3 lowongan baru untuk data analyst</p>
<table>
<tr><td><a href="https://www.linkedin.com/comm/jobs/view/4111/?trackingId=abc"><img src="logo"></a></td>
    <td><a href="https://www.linkedin.com/comm/jobs/view/4111/?trackingId=def">Data Analyst</a><br>PT Satu &middot; Jakarta</td></tr>
<tr><td><a href="https://www.linkedin.com/comm/jobs/view/4222/?refId=1">BI Intern</a><br>PT Dua &middot; Bandung</td></tr>
<tr><td><a href="https://www.linkedin.com/comm/jobs/view/4333/">Product Analyst</a><br>PT Tiga &middot; Remote</td></tr>
</table>
<a href="https://www.linkedin.com/comm/jobs/search?keywords=data">Lihat semua</a>
<p>Anda menerima email ini karena berlangganan</p>
</body></html>"""


def test_email_tiga_lowongan_menjadi_tiga_item():
    items = split_email("m1", "3 lowongan baru", ALERT, "")

    assert [i["url"] for i in items] == [f"https://www.linkedin.com/jobs/view/{n}" for n in (4111, 4222, 4333)]
    assert items[0]["raw"] == "Data Analyst\nPT Satu · Jakarta"
    assert "PT Satu" not in items[1]["raw"]
    assert "berlangganan" not in items[2]["raw"] and "Lihat semua" not in items[2]["raw"]


def test_satu_lowongan_memakai_seluruh_isi_email():
    html = '<p>PT Satu mencari Data Analyst. Syarat: SQL.</p><a href="https://id.jobstreet.com/job/991?ref=x">Lamar</a>'

    items = split_email("m2", "Lowongan untukmu", html, "")

    assert len(items) == 1
    assert items[0]["url"] == "https://id.jobstreet.com/job/991"
    assert "Syarat: SQL" in items[0]["raw"]


def test_link_tidak_dikenali_email_tetap_diproses_utuh():
    items = split_email("m3", "Alert", '<a href="https://klik.example/ab12">Data Analyst</a> PT X', "")

    assert items == [{"source": "email-alert", "url": "gmail:m3", "raw": "Alert\nData Analyst PT X"}]


def test_email_kosong_tidak_menghasilkan_item():
    assert split_email("m4", "", "", "") == []


@pytest.mark.parametrize("href, expected", [
    ("https://id.jobstreet.com/job/8123?utm=1#x", "https://id.jobstreet.com/job/8123"),
    ("https://glints.com/id/opportunities/jobs/data-analyst/9f1c-22?utm=1",
     "https://glints.com/id/opportunities/jobs/data-analyst/9f1c-22"),
    ("https://id.indeed.com/rc/clk?jk=ab12&from=ja", "https://id.indeed.com/viewjob?jk=ab12"),
    ("https://dealls.com/loker/data-analyst~pt-x", "https://dealls.com/loker/data-analyst~pt-x"),
    ("https://klik.example/r?url=https%3A%2F%2Fid.jobstreet.com%2Fjob%2F77%3Fa%3D1", "https://id.jobstreet.com/job/77"),
    ("https://www.linkedin.com/comm/jobs/alerts/123", None),
    ("https://www.linkedin.com/jobs/search?keywords=data", None),
    ("https://id.jobstreet.com/", None),
    ("mailto:hr@x.id", None),
    ("http://[rusak", None),
])
def test_job_url(href, expected):
    assert job_url(href) == expected
