import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest


@pytest.fixture()
def app(tmp_path, monkeypatch):
    db_path = tmp_path / "test.db"
    data_dir = tmp_path / "data"
    generated_dir = tmp_path / "generated"
    signature_dir = data_dir / "signatures"
    monkeypatch.setenv("SRGPC_DB_PATH", str(db_path))
    monkeypatch.setenv("SRGPC_GENERATED_DIR", str(generated_dir))
    monkeypatch.setenv("SRGPC_SIGNATURE_DIR", str(signature_dir))
    monkeypatch.setenv("SRGPC_TESTING", "1")
    monkeypatch.setenv("SRGPC_SESSION_KEY", "test-session-key")
    monkeypatch.setenv("SRGPC_ADMIN_USERNAME", "ADMIN")
    monkeypatch.setenv("SRGPC_ADMIN_PASSWORD", "0000")
    from app import app as flask_app
    flask_app.config.update(TESTING=True, RATELIMIT_ENABLED=False)
    with flask_app.test_client() as client:
        yield flask_app, client


def csrf(html):
    match = re.search(r'<meta name="csrf-token" content="([^"]+)"', html)
    assert match
    return match.group(1)


def test_healthz_reports_database_fallback_when_object_storage_is_optional(app, monkeypatch):
    flask_app, client = app
    import app as app_module
    monkeypatch.setattr(app_module, "storage_configured", lambda: False)

    response = client.get("/healthz")
    payload = response.get_json()
    assert response.status_code == 200
    assert payload["status"] == "ok"
    assert payload["checks"]["database"] == "ok"
    assert payload["checks"]["storage"] == "database_fallback"


def test_csrf_rejects_state_change_without_token(app):
    _, client = app
    response = client.post("/login", data={"role": "admin", "username": "ADMIN", "password": "0000"})
    assert response.status_code == 403
    assert "CSRF" in response.get_json()["error"]


def test_admin_login_with_csrf(app):
    _, client = app
    page = client.get("/")
    token = csrf(page.get_data(as_text=True))
    response = client.post(
        "/login",
        data={"role": "admin", "username": "ADMIN", "password": "0000", "_csrf_token": token},
        follow_redirects=False,
    )
    assert response.status_code == 302
    assert response.headers["Location"].endswith("/admin")


def test_admin_interface_keeps_only_core_request_navigation(app):
    _, client = app
    login_page = client.get("/")
    token = csrf(login_page.get_data(as_text=True))
    login = client.post(
        "/login",
        data={"role": "admin", "username": "ADMIN", "password": "0000", "_csrf_token": token},
        follow_redirects=False,
    )
    assert login.status_code == 302

    dashboard = client.get("/admin")
    assert dashboard.status_code == 200
    dashboard_html = dashboard.get_data(as_text=True)
    assert "Generate Certificate" in dashboard_html
    assert "Requests" in dashboard_html
    assert "Certificates" in dashboard_html
    assert "Verify" in dashboard_html
    assert "Reports" not in dashboard_html
    assert 'href="/admin/analytics"' not in dashboard_html

    analytics = client.get("/admin/analytics", follow_redirects=False)
    assert analytics.status_code == 302
    assert analytics.headers["Location"].endswith("/admin")

    requests_page = client.get("/admin/requests")
    assert requests_page.status_code == 200
    requests_html = requests_page.get_data(as_text=True)
    assert 'name="q"' in requests_html
    assert "Pending" in requests_html
    assert "Under Review" not in requests_html
    for field in ("department", "programme", "semester", "from_date", "to_date"):
        assert f'name="{field}"' not in requests_html
    assert "Export CSV" not in requests_html
    assert "Export PDF" not in requests_html




def test_admin_archive_students_and_batch_are_kept_simple(app):
    _, client = app
    login_page = client.get("/")
    token = csrf(login_page.get_data(as_text=True))
    login = client.post(
        "/login",
        data={"role": "admin", "username": "ADMIN", "password": "0000", "_csrf_token": token},
        follow_redirects=False,
    )
    assert login.status_code == 302

    dashboard_html = client.get("/admin").get_data(as_text=True)
    assert 'href="/admin/students"' in dashboard_html
    assert "Students" in dashboard_html
    assert "Bulk Generation" not in dashboard_html

    archive = client.get("/admin/certificates")
    assert archive.status_code == 200
    archive_html = archive.get_data(as_text=True)
    assert 'name="q"' in archive_html
    for field in ("department", "programme", "academic_year", "certificate_type", "cert_status", "from_date", "to_date"):
        assert f'name="{field}"' not in archive_html
    assert "Export CSV" not in archive_html
    assert "Export PDF" not in archive_html

    directory = client.get("/admin/students")
    assert directory.status_code == 200
    directory_html = directory.get_data(as_text=True)
    assert "Student Directory" in directory_html
    assert 'name="q"' in directory_html
    assert "Reset" not in directory_html
    assert 'name="department"' not in directory_html

    single = client.get("/admin/generate")
    assert single.status_code == 200
    single_html = single.get_data(as_text=True)
    assert "Batch from CSV" in single_html
    assert 'href="/admin/bulk"' in single_html

    batch = client.get("/admin/bulk")
    assert batch.status_code == 200
    batch_html = batch.get_data(as_text=True)
    assert "Generate Certificate" in batch_html
    assert "Single certificate" in batch_html
    assert "Bulk Generation" not in batch_html


def test_legacy_under_review_requests_appear_as_pending_in_admin(app):
    from app import get_db

    _, client = app
    login_page = client.get("/")
    token = csrf(login_page.get_data(as_text=True))
    login = client.post(
        "/login",
        data={"role": "admin", "username": "ADMIN", "password": "0000", "_csrf_token": token},
        follow_redirects=False,
    )
    assert login.status_code == 302

    with get_db() as db:
        student = db.execute(
            "INSERT INTO students(username,password_hash,mobile,roll_number,gmail,name,created_at) "
            "VALUES('legacy-student','hash','9000000000','LEGACY001','legacy@example.com','Legacy Student','2026-11-01') "
            "RETURNING id"
        ).fetchone()
        db.execute(
            "INSERT INTO certificate_requests(student_id,name,roll_number,request_type,activity,position,status,created_at,note) "
            "VALUES(?,?,?,?,?,?,?,?,?)",
            (student["id"],"Legacy Student","LEGACY001","Achievement","Old Event","First","Under Review","2026-11-02","Old request"),
        )
        db.commit()

    page = client.get("/admin/requests?status=Pending")
    html = page.get_data(as_text=True)
    assert page.status_code == 200
    assert "Legacy Student" in html
    assert "Under Review" not in html
    assert "Review request" in html



def test_site_wide_responsive_layout_is_loaded_on_all_screen_types():
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    css_path = root / "static" / "responsive-layout.css"
    css = css_path.read_text(encoding="utf-8")

    # The same final responsive layer applies to the signed-in portal and
    # the standalone login, registration, verification and error screens.
    for name in ("base.html", "login.html", "register.html", "public_verify.html", "404.html", "500.html"):
        template = (root / "templates" / name).read_text(encoding="utf-8")
        assert "responsive-layout.css" in template
        assert 'name="viewport"' in template

    # Desktop layout must shrink safely, while smaller screens reflow.
    assert "grid-template-columns: var(--portal-sidebar-width) minmax(0, 1fr)" in css
    assert "min-width: 0 !important" in css
    assert "@media (max-width: 1080px)" in css
    assert "@media (max-width: 820px)" in css
    assert "@media (max-width: 560px)" in css

    # Long content is contained by its own component, not by the page width.
    assert "overflow-x: auto !important" in css
    assert "overscroll-behavior-x: contain" in css
    assert "body.glass-ui.portal-simple .table-wrap" in css
    assert "body.glass-ui.portal-simple .action-cell" in css

    # Short/tall viewport ratios must not lock the sidebar to a fixed content
    # height; it scrolls independently while the main document remains fluid.
    assert "100svh" in css
    assert "overflow-y: auto !important" in css
    assert "body.public-verify" in css
    assert "body.auth-body" in css

def test_security_headers(app):
    _, client = app
    response = client.get("/")
    assert response.headers["X-Content-Type-Options"] == "nosniff"
    assert response.headers["X-Frame-Options"] == "DENY"
    assert "Content-Security-Policy" in response.headers
    assert "X-Request-ID" in response.headers

def test_login_has_accessibility_and_branding_markers(app):
    _, client = app
    response = client.get("/")
    html = response.get_data(as_text=True)
    assert 'Skip to login form' in html
    assert 'Certificate Management System' in html
    assert 'college_logo.png' in html
    assert 'id="login-main"' in html
    assert 'aria-pressed="true"' in html


def test_custom_404_state(app):
    _, client = app
    response = client.get("/this-page-does-not-exist")
    assert response.status_code == 404
    html = response.get_data(as_text=True)
    assert "This page isn't available" in html


def test_all_certificate_templates_render(app, tmp_path):
    from app import TEMPLATES as APP_TEMPLATES
    from certificate_renderer import TEMPLATES as RENDER_TEMPLATES, draw_certificate

    assert len(APP_TEMPLATES) == 20
    assert set(APP_TEMPLATES) == set(RENDER_TEMPLATES)

    sample = {
        "name": "Aarav Sharma",
        "roll_number": "CSE24017",
        "activity": "National Technical Innovation Challenge",
        "position": "First Position",
        "certificate_type": "Achievement",
        "academic_year": "2026-27",
        "certificate_id": "SRGPC-2026-TEST01",
        "font_family": "Helvetica",
        "title": "CERTIFICATE OF ACHIEVEMENT",
    }
    for template in RENDER_TEMPLATES:
        output = tmp_path / f"{template}.pdf"
        draw_certificate(output, {**sample, "template": template}, "https://example.com/verify/SRGPC-2026-TEST01")
        pdf = output.read_bytes()
        assert pdf.startswith(b"%PDF")
        assert len(pdf) > 2000


def test_signature_library_persists_named_drawings(app, tmp_path):
    import base64
    from app import current_signature_path, get_db, save_signature_data, set_setting

    png = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
    save_signature_data(
        "teacher",
        "data:image/png;base64," + png,
        "Dr. R. K. Sharma Signature",
    )

    with get_db() as db:
        row = db.execute(
            "SELECT name,filename,mime_type,data_base64 FROM signature_library WHERE kind='teacher' ORDER BY id DESC LIMIT 1"
        ).fetchone()
    assert row is not None
    assert row["name"] == "Dr. R. K. Sharma Signature"
    assert row["mime_type"] == "image/png"
    assert base64.b64decode(row["data_base64"]) == base64.b64decode(png)

    active = current_signature_path("teacher")
    assert active and active.exists()
    active.unlink()
    restored = current_signature_path("teacher")
    assert restored and restored.exists()
    assert restored.read_bytes() == base64.b64decode(png)

    set_setting("teacher_signature", "")


def test_named_signature_survives_logout_and_login(app):
    import base64
    from app import save_signature_data

    _, client = app
    png = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
    save_signature_data("principal", "data:image/png;base64," + png, "Principal Office Signature")

    login_page = client.get("/")
    token = csrf(login_page.get_data(as_text=True))
    logged_in = client.post(
        "/login",
        data={"role": "admin", "username": "ADMIN", "password": "0000", "_csrf_token": token},
        follow_redirects=False,
    )
    assert logged_in.status_code == 302
    client.get("/logout")

    relogin_page = client.get("/")
    relogin_token = csrf(relogin_page.get_data(as_text=True))
    relogin = client.post(
        "/login",
        data={"role": "admin", "username": "ADMIN", "password": "0000", "_csrf_token": relogin_token},
        follow_redirects=False,
    )
    assert relogin.status_code == 302
    page = client.get("/admin/signatures")
    assert page.status_code == 200
    html = page.get_data(as_text=True)
    assert "Principal Office Signature" in html
    assert "Saved Signature Library" in html
    assert "Currently active" in html



def test_generate_form_omits_non_certificate_academic_fields(app):
    _, client = app
    page = client.get("/")
    token = csrf(page.get_data(as_text=True))
    login = client.post(
        "/login",
        data={"role":"admin","username":"ADMIN","password":"0000","_csrf_token":token},
        follow_redirects=False,
    )
    assert login.status_code == 302
    response = client.get("/admin/generate")
    assert response.status_code == 200
    html = response.get_data(as_text=True)
    assert 'name="department"' not in html
    assert 'name="programme"' not in html
    assert 'name="semester"' not in html



def test_legacy_template_display_falls_back_safely(app):
    flask_app, _ = app
    from flask import render_template_string
    with flask_app.test_request_context("/"):
        html = render_template_string(
            "{{ templates.get(item.template, {}).get('name', 'Legacy Certificate') }}",
            item={"template": "nss_seven_day"},
            templates={"classic": {"name": "Classic Gold"}},
        )
    assert html.strip() == "Legacy Certificate"


def test_student_certificate_wallet_hides_template_names(app):
    flask_app, _ = app
    from flask import render_template
    with flask_app.test_request_context("/student/certificates"):
        html = render_template(
            "student_certificates.html",
            student={"name":"Test Student","roll_number":"CSE0001"},
            certs=[{
                "status":"Valid","created_at":"2026-10-05",
                "position":"1st","activity":"Competition","certificate_type":"Achievement",
                "academic_year":"2026-27","template":"royal","certificate_id":"TEST-001",
                "filename":"TEST-001.pdf",
            }],
            search_name="",
            templates={"royal":{"name":"Royal Violet"}},
        )
    assert "2026-27" in html
    assert "Royal Violet" not in html


def test_pwa_assets_are_available(app):
    _, client = app
    manifest = client.get("/static/manifest.webmanifest")
    assert manifest.status_code == 200
    assert manifest.headers["Content-Type"].startswith("application/manifest+json")
    body = manifest.get_json()
    assert body["display"] == "standalone"
    assert body["start_url"] == "/"
    worker = client.get("/sw.js")
    assert worker.status_code == 200
    assert worker.headers["Service-Worker-Allowed"] == "/"
    assert "Cache-Control" in worker.headers


def test_mobile_google_oauth_state_is_self_contained(app):
    flask_app, _ = app
    with flask_app.test_request_context("/"):
        from app import _create_mobile_google_state, _read_mobile_google_state
        state = _create_mobile_google_state("student")
        payload = _read_mobile_google_state(state)
        assert payload["mobile"] is True
        assert payload["login_mode"] == "student"
        assert _read_mobile_google_state(state[:-1] + ("0" if state[-1] != "0" else "1")) is None


def test_mobile_oauth_handoff_is_one_time(app):
    flask_app, _ = app
    with flask_app.test_request_context("/"):
        from app import _create_mobile_oauth_handoff, _consume_mobile_oauth_handoff
        token = _create_mobile_oauth_handoff({
            "login_mode": "student",
            "pending_google": {"sub": "test-sub", "gmail": "test@gmail.com", "name": "Test"},
        })
        first = _consume_mobile_oauth_handoff(token)
        second = _consume_mobile_oauth_handoff(token)
    assert first["login_mode"] == "student"
    assert second is None


def test_mobile_complete_rejects_unknown_token(app):
    _, client = app
    response = client.get("/auth/mobile/complete?token=definitely-invalid")
    assert response.status_code == 302
    assert response.headers["Location"].endswith("/")


def test_mobile_oauth_state_can_be_created_and_consumed(app):
    flask_app, _ = app
    from app import _create_mobile_google_state, _read_mobile_google_state
    with flask_app.app_context():
        state = _create_mobile_google_state("student")
        row = _read_mobile_google_state(state)
        assert row is not None
        assert row["login_mode"] == "student"
        assert _read_mobile_google_state(state) is not None


def test_mobile_oauth_response_returns_app_callback(app):
    flask_app, _ = app
    from app import _mobile_oauth_response
    with flask_app.app_context():
        html = _mobile_oauth_response("abc123")
        assert "oauth2callback?token=abc123" in html


def _create_test_student(client):
    import secrets
    from app import get_db
    from werkzeug.security import generate_password_hash
    from datetime import datetime

    suffix = secrets.token_hex(4)
    username = f"student-test-{suffix}"
    roll_number = f"CSETEST{suffix.upper()}"
    gmail = f"{username}@gmail.com"
    with get_db() as db:
        cursor = db.execute(
            "INSERT INTO students(username,password_hash,mobile,roll_number,gmail,name,created_at) VALUES(?,?,?,?,?,?,?)",
            (username, generate_password_hash("student-pass"), "9999999999", roll_number, gmail, "Test Student", datetime.now().isoformat(timespec="seconds")),
        )
        student_id = cursor.lastrowid
        db.commit()
    with client.session_transaction() as session_data:
        session_data["role"] = "student"
        session_data["student_id"] = student_id
        session_data["username"] = username
    return student_id, roll_number


def test_student_request_page_uses_one_respectful_free_text_box(app):
    _, client = app
    _create_test_student(client)
    response = client.get("/student/request")
    assert response.status_code == 200
    html = response.get_data(as_text=True)
    assert 'name="request_text"' in html
    assert 'name="request_type"' not in html
    assert 'name="activity"' not in html
    assert 'name="position"' not in html
    assert "Requesting as" in html
    assert "student-request-account" in html
    assert "What certificate would you like to request?" not in html
    assert "Describe what you need in your own words." not in html


def test_student_free_text_request_uses_registered_identity(app):
    _, client = app
    student_id, roll_number = _create_test_student(client)
    page = client.get("/student/request")
    token = csrf(page.get_data(as_text=True))
    response = client.post(
        "/student/request",
        data={"_csrf_token": token, "request_text": "I need a certificate for volunteering at the college technical fest."},
        follow_redirects=False,
    )
    assert response.status_code == 302
    from app import get_db
    with get_db() as db:
        row = db.execute(
            "SELECT name,roll_number,request_type,activity,position,note FROM certificate_requests WHERE student_id=? ORDER BY id DESC LIMIT 1",
            (student_id,),
        ).fetchone()
    assert row is not None
    assert row["name"] == "Test Student"
    assert row["roll_number"] == roll_number
    assert row["request_type"] == "Other"
    assert row["activity"] == "Student request"
    assert row["note"] == "I need a certificate for volunteering at the college technical fest."


def test_certificate_layout_header_footer_clearance(app):
    from pathlib import Path
    import certificate_renderer as renderer

    root = Path(__file__).resolve().parents[1]
    preview = (root / "static" / "app.js").read_text(encoding="utf-8")

    # Keep the crest clear of the institute label and leave generous gaps
    # between the institution, title, subtitle, and body copy.
    assert renderer.LOGO_CENTER_Y - renderer.LOGO_MAX_H / 2 > renderer.INSTITUTION_Y
    assert renderer.INSTITUTION_Y - renderer.TITLE_Y >= 40
    assert renderer.TITLE_Y - renderer.SUBTITLE_Y >= 25
    assert renderer.SUBTITLE_Y - renderer.PRESENTED_TO_Y >= 28

    # Reserve a distinct footer zone and keep the QR panel inside the frame.
    assert renderer.FOOTER_TEXT_Y == 50
    assert renderer.FOOTER_TEXT_Y - renderer.QR_BOX_Y >= 20
    assert renderer.LOGO_MAX_W == 64 and renderer.LOGO_MAX_H == 64
    assert renderer.QR_BOX_X + renderer.QR_BOX <= renderer.PAGE_W - 40
    assert renderer.SIGNATURE_LINE_Y > renderer.QR_BOX_Y + 80

    # The live SVG preview must use the same spacing and no crest-crossing rule.
    assert "addImage(svg,stage.dataset.logoUrl,cx-32,40,64,64)" in preview
    assert "addText(svg,'SRGPC',cx,125" in preview
    assert "addText(svg,'CERTIFICATE OF ACHIEVEMENT',cx,169" in preview
    assert "Roll No." in preview and "footerBaselines" in preview
    assert "footer.rollX,footerY" in preview
    assert "footer.typeX,footerY" in preview and "footer.idX,footerY" in preview
    assert "Protected footer panel" not in preview
    assert "addRect(svg,qrX,475,96,96" not in preview
    assert "addQrTransparencyFilter" not in preview
    assert "filter:'url(#qr-transparent-bg)'" not in preview
    assert "addImage(svg,qrUrl,qrX+14,485,68,68,{'image-rendering':'pixelated'})" in preview
    assert "M80 544 L220 544" not in preview
    renderer_source = (root / "certificate_renderer.py").read_text(encoding="utf-8")
    assert "c.line(80,52,220,52)" not in renderer_source
    assert "FOOTER_PANEL_BOTTOM" not in renderer_source
    assert "addLine(svg,36,84,806,84" not in preview





def test_qr_preview_toggle_and_certificate_qr_background_are_transparent(app):
    from pathlib import Path
    from PIL import Image
    import certificate_renderer as renderer

    root = Path(__file__).resolve().parents[1]
    preview = (root / "static" / "app.js").read_text(encoding="utf-8")
    generator = (root / "templates" / "admin_generate.html").read_text(encoding="utf-8")
    base = (root / "templates" / "base.html").read_text(encoding="utf-8")
    renderer_source = (root / "certificate_renderer.py").read_text(encoding="utf-8")

    # A transparent quiet zone lets the selected certificate paper show through.
    qr_image = renderer.make_qr_image("https://example.com/verify/preview", foreground="#202124")
    assert qr_image.mode == "RGBA"
    assert qr_image.getpixel((0, 0))[3] == 0
    assert any(
        qr_image.getpixel((x, y))[:3] == (32, 33, 36)
        and qr_image.getpixel((x, y))[3] == 255
        for y in range(qr_image.height)
        for x in range(qr_image.width)
    )

    # The browser QR assets are PNGs with genuinely transparent quiet zones.
    dark_preview = Image.open(root / "static" / "preview_qr.png").convert("RGBA")
    light_preview = Image.open(root / "static" / "preview_qr_light.png").convert("RGBA")
    assert dark_preview.size == (37, 37)
    assert light_preview.size == (37, 37)
    assert dark_preview.getpixel((0, 0))[3] == 0
    assert light_preview.getpixel((0, 0))[3] == 0
    assert any(px[3] == 255 and px[:3] == (32, 33, 36) for px in dark_preview.getdata())
    assert any(px[3] == 255 and px[:3] == (255, 255, 255) for px in light_preview.getdata())
    assert all(px[3] == 0 or px[:3] == (32, 33, 36) for px in dark_preview.getdata())
    assert all(px[3] == 0 or px[:3] == (255, 255, 255) for px in light_preview.getdata())

    # Unchecking the option forces an immediate full redraw, and the JS cache
    # version changes so browsers do not keep a previous preview implementation.
    assert "const includeQr=qrToggle ? qrToggle.checked : true;" in preview
    assert "qrToggle.addEventListener('change',refreshQr)" in preview
    assert "qrToggle.addEventListener('input',refreshQr)" in preview
    assert "app.js', v='19'" in base

    # Both certificate themes use separate transparent QR assets; no tile/filter.
    assert "addQrTransparencyFilter" not in preview
    assert "SCAN TO VERIFY" not in preview
    assert "SCAN TO VERIFY" not in renderer_source
    assert "data-qr-light-url=" in generator
    assert "stage.dataset.qrLightUrl" in preview
    assert "addRect(svg,qrX,475,96,96" not in preview
    assert "roundRect(QR_BOX_X, QR_BOX_Y, QR_BOX, QR_BOX" not in renderer_source
    assert "foreground=theme[\"ink\"]" in renderer_source

def test_admin_can_issue_pending_request_to_linked_student_account(app):
    from app import get_db

    _, client = app
    student_id, original_roll = _create_test_student(client)

    # Submit a request as the student using their authenticated identity.
    student_page = client.get("/student/request")
    student_token = csrf(student_page.get_data(as_text=True))
    submitted = client.post(
        "/student/request",
        data={
            "_csrf_token": student_token,
            "request_text": "Please provide my participation certificate for the annual technical fest.",
        },
        follow_redirects=False,
    )
    assert submitted.status_code == 302

    with get_db() as db:
        request_row = db.execute(
            "SELECT * FROM certificate_requests WHERE student_id=? ORDER BY id DESC LIMIT 1",
            (student_id,),
        ).fetchone()
        assert request_row is not None
        request_id = request_row["id"]

        # Simulate a profile update after the request was first submitted.
        # The live student profile, not the stale request snapshot, must issue
        # the certificate and remain its permanent account owner.
        db.execute(
            "UPDATE students SET name=?, roll_number=? WHERE id=?",
            ("Current Profile Name", "CSECURRENT01", student_id),
        )
        db.execute(
            "UPDATE certificate_requests SET name=?, roll_number=? WHERE id=?",
            ("Old Request Snapshot", original_roll, request_id),
        )
        db.commit()

    # Sign in as admin without moving the request through the old review step.
    with client.session_transaction() as session_data:
        session_data.clear()
    login_page = client.get("/")
    admin_token = csrf(login_page.get_data(as_text=True))
    login = client.post(
        "/login",
        data={
            "role": "admin",
            "username": "ADMIN",
            "password": "0000",
            "_csrf_token": admin_token,
        },
        follow_redirects=False,
    )
    assert login.status_code == 302

    detail = client.get(f"/admin/request/{request_id}")
    assert detail.status_code == 200
    detail_html = detail.get_data(as_text=True)
    assert "Current Profile Name" in detail_html
    assert "CSECURRENT01" in detail_html
    assert "Generate &amp; send to student" in detail_html
    assert "readonly" in detail_html

    # Direct generation from Pending must succeed; no /review POST required.
    generate_token = csrf(detail_html)
    generated = client.post(
        f"/admin/request/{request_id}/generate",
        data={
            "_csrf_token": generate_token,
            "certificate_type": "Participation",
            "activity": "Annual Technical Fest",
            "position": "Volunteer",
            "template": "classic",
            "font_family": "Helvetica",
        },
        follow_redirects=False,
    )
    assert generated.status_code == 302

    with get_db() as db:
        request_after = db.execute(
            "SELECT status,certificate_id FROM certificate_requests WHERE id=?",
            (request_id,),
        ).fetchone()
        certificate = db.execute(
            "SELECT * FROM certificates WHERE certificate_id=?",
            (request_after["certificate_id"],),
        ).fetchone()
        notification = db.execute(
            "SELECT * FROM notifications WHERE student_id=? AND title='Certificate generated' ORDER BY id DESC LIMIT 1",
            (student_id,),
        ).fetchone()

    assert request_after["status"] == "Generated"
    assert certificate is not None
    assert certificate["request_id"] == request_id
    assert certificate["name"] == "Current Profile Name"
    assert certificate["roll_number"] == "CSECURRENT01"
    assert certificate["activity"] == "Annual Technical Fest"
    assert notification is not None

    # The issued PDF and detail page belong to that exact account even if its
    # roll number later changes; another student with a different ID cannot see it.
    with get_db() as db:
        db.execute("UPDATE students SET roll_number='CSEUPDATED02' WHERE id=?", (student_id,))
        db.commit()
    with client.session_transaction() as session_data:
        session_data.clear()
        session_data["role"] = "student"
        session_data["student_id"] = student_id
    wallet = client.get("/student/certificates")
    assert wallet.status_code == 200
    assert request_after["certificate_id"] in wallet.get_data(as_text=True)
    student_detail = client.get(f"/student/certificate/{request_after['certificate_id']}")
    assert student_detail.status_code == 200
    download = client.get(f"/download/{certificate['filename']}")
    assert download.status_code == 200
    assert download.data.startswith(b"%PDF")

    other_student_id, _ = _create_test_student(client)
    assert other_student_id != student_id
    denied_detail = client.get(f"/student/certificate/{request_after['certificate_id']}")
    assert denied_detail.status_code == 404
    denied_download = client.get(f"/download/{certificate['filename']}")
    assert denied_download.status_code == 403


def test_mobile_student_layout_has_stacked_actions_and_compact_request_ui(app):
    root = Path(__file__).resolve().parents[1]
    mobile_css = (root / "static" / "mobile-polish.css").read_text(encoding="utf-8")
    request_template = (root / "templates" / "student_request.html").read_text(encoding="utf-8")
    wallet_template = (root / "templates" / "student_certificates.html").read_text(encoding="utf-8")

    assert "grid-template-columns: minmax(0, 1fr) !important" in mobile_css
    assert ".glass-ui .notification-row" in mobile_css
    assert ".glass-ui .panel-head" in mobile_css
    assert "student-request-account" in request_template
    assert "What certificate would you like to request?" not in request_template
    assert "No name search is required" not in wallet_template


def test_all_certificate_templates_and_fonts_use_aligned_safe_areas(monkeypatch):
    """Exercise every selectable PDF theme, all supported fonts and its real page box."""
    import re
    from io import BytesIO

    import app as portal
    import certificate_renderer as renderer
    from reportlab.pdfbase.pdfmetrics import stringWidth

    assert set(portal.TEMPLATES) == set(renderer.TEMPLATES)
    assert len(renderer.TEMPLATES) == 20

    # The browser preview must use the same page baselines and asymmetric
    # content centers as the authoritative PDF renderer.
    root = Path(__file__).resolve().parents[1]
    preview_js = (root / "static" / "app.js").read_text(encoding="utf-8")
    assert "opts.baseline||'alphabetic'" in preview_js
    assert "contentCenters={modern:462,skyline:468,coastal:442}" in preview_js
    assert "footerLayouts" in preview_js

    original_fit = renderer.draw_fit_centered
    original_logo = renderer._logo
    original_signature = renderer.draw_signature

    for template in renderer.TEMPLATES:
        left, right = renderer.content_bounds(template)
        center = renderer.content_center(template)
        assert center == pytest.approx((left + right) / 2, abs=0.01)

        # Signature rules are mirrored around the same visual center and stay
        # inside the content rail for each template.
        signature_xs = renderer.signature_centers(template)
        assert sum(signature_xs) / 2 == pytest.approx(center, abs=0.01)
        assert signature_xs[0] - 80 >= left
        assert signature_xs[1] + 80 <= right

        # Footer columns must not touch one another or collide with the QR box.
        roll_x, roll_w, type_x, type_w, cert_x, cert_w = renderer._footer_positions(template)
        footer_regions = [
            (roll_x - roll_w / 2, roll_x + roll_w / 2),
            (type_x - type_w / 2, type_x + type_w / 2),
            (cert_x - cert_w / 2, cert_x + cert_w / 2),
        ]
        assert footer_regions[0][1] < footer_regions[1][0]
        assert footer_regions[1][1] < footer_regions[2][0]
        assert footer_regions[0][0] >= left
        assert footer_regions[2][1] < renderer.QR_BOX_X

        for family in renderer.FONT_OPTIONS:
            fit_records = []
            logo_records = []
            signature_records = []

            def checked_fit(canvas, text, font, x, y, max_width, start_size, min_size, color, step=0.5):
                size = original_fit(canvas, text, font, x, y, max_width, start_size, min_size, color, step)
                width = stringWidth(renderer._safe_text(text), font, size)
                assert width <= max_width + 0.1, (template, family, text, width, max_width, size)
                fit_records.append((text, x, y, max_width, size))
                return size

            def checked_logo(canvas, path, x, y, max_w=62, max_h=62):
                logo_records.append((x, y, max_w, max_h))
                return original_logo(canvas, path, x, y, max_w, max_h)

            def checked_signature(canvas, path, center_x, line_y, label, font, ink, line_color):
                signature_records.append(center_x)
                return original_signature(canvas, path, center_x, line_y, label, font, ink, line_color)

            monkeypatch.setattr(renderer, "draw_fit_centered", checked_fit)
            monkeypatch.setattr(renderer, "_logo", checked_logo)
            monkeypatch.setattr(renderer, "draw_signature", checked_signature)

            target = BytesIO()
            renderer.draw_certificate(
                target,
                {
                    "template": template,
                    "font_family": family,
                    "name": "Shashwat Solanki",
                    "roll_number": "CSE2026-24039C04060",
                    "activity": "Inter-College Technical Festival and Innovation Challenge 2026",
                    "position": "First Place / Overall Winner",
                    "certificate_type": "Workshop / Training",
                    "academic_year": "2026-27",
                    "certificate_id": "SRGPC-2026-DF4971159AF1",
                },
                verification_url=None,
                logo_path=None,
                show_qr=False,
            )
            pdf = target.getvalue()
            assert pdf.startswith(b"%PDF-")
            page_box = re.search(
                rb"/MediaBox\s*\[\s*0\s+0\s+([0-9.]+)\s+([0-9.]+)\s*\]",
                pdf,
            )
            assert page_box, (template, family, "missing PDF page box")
            page_width, page_height = map(float, page_box.groups())
            assert page_width == pytest.approx(renderer.PAGE_W, abs=0.02)
            assert page_height == pytest.approx(renderer.PAGE_H, abs=0.02)
            assert page_width > page_height  # A4 landscape, not a portrait crop.

            assert len(logo_records) == 1
            assert logo_records[0][0] == pytest.approx(center, abs=0.01)
            assert logo_records[0][1] == renderer.LOGO_CENTER_Y
            assert logo_records[0][2:] == (renderer.LOGO_MAX_W, renderer.LOGO_MAX_H)

            assert len(signature_records) == 2
            assert signature_records == pytest.approx(signature_xs, abs=0.01)

            header_positions = {
                text: x for text, x, _y, _width, _size in fit_records
                if text in {"SRGPC", "CERTIFICATE OF ACHIEVEMENT"}
            }
            assert header_positions["SRGPC"] == pytest.approx(center, abs=0.01)
            assert header_positions["CERTIFICATE OF ACHIEVEMENT"] == pytest.approx(center, abs=0.01)


def test_certificate_content_bounds_cover_all_three_asymmetric_frames():
    import certificate_renderer as renderer

    expected = {
        "modern": (106.0, renderer.PAGE_W - renderer.SAFE),
        "skyline": (118.0, renderer.PAGE_W - renderer.SAFE),
        "coastal": (66.0, renderer.PAGE_W - renderer.SAFE),
    }
    assert renderer.TEMPLATE_CONTENT_BOUNDS == expected

    for template in renderer.TEMPLATES:
        left, right = renderer.content_bounds(template)
        assert left >= 0
        assert right <= renderer.PAGE_W
        assert right > left
        assert renderer.content_center(template) == pytest.approx((left + right) / 2, abs=0.01)


def test_original_certificate_style_is_restored_and_preview_cache_is_fresh():
    root = Path(__file__).resolve().parents[1]
    base_template = (root / "templates" / "base.html").read_text(encoding="utf-8")
    preview = (root / "static" / "app.js").read_text(encoding="utf-8")
    renderer = (root / "certificate_renderer.py").read_text(encoding="utf-8")

    # Keep the single-line footer and crest scale while keeping frame art outside content zones.
    assert "filename='app.js', v='19'" in base_template
    assert "Protected footer panel" not in preview
    assert "addText(svg,'SRGPC',cx,125" in preview
    assert "addImage(svg,stage.dataset.logoUrl,cx-32,40,64,64)" in preview
    assert "M80 544 L220 544" not in preview
    assert "FOOTER_TEXT_Y = 50" in renderer
    assert "FOOTER_PANEL_BOTTOM" not in renderer




def test_all_template_frame_art_stays_clear_of_footer_and_qr_zones():
    from pathlib import Path
    import certificate_renderer as renderer

    root = Path(__file__).resolve().parents[1]
    preview = (root / "static" / "app.js").read_text(encoding="utf-8")
    pdf_frame = (root / "certificate_renderer.py").read_text(encoding="utf-8")

    assert len(renderer.TEMPLATES) == 20
    # Academic Blueprint: remove long top/bottom guide lines.
    assert "c.line(50, 58, 182, 58)" not in pdf_frame
    assert "addLine(svg,50,537,182,537" not in preview

    # Lower corner ornaments are kept out of the footer/QR bands.
    assert "[(60, PAGE_H-60),(PAGE_W-60, PAGE_H-60)]" in pdf_frame
    assert "[[60,60],[782,60]]" in preview
    assert "[(56,56),(PAGE_W-56,56),(56,PAGE_H-56)" not in pdf_frame
    assert "[[56,56],[786,56],[56,539]" not in preview
    assert "[(54,PAGE_H-54,16,-18),(PAGE_W-54,PAGE_H-54,-16,-18)]" in pdf_frame
    assert "[[54,56,16,18],[788,56,-16,18]]" in preview
    assert "[(56,56),(PAGE_W-56,56),(56,PAGE_H-56)" not in pdf_frame
    assert "[[56,56],[786,56],[56,539]" not in preview

    # Copper Ledger marks start above the protected signature/footer/QR band.
    assert "for y in range(134, int(PAGE_H-85), 24)" in pdf_frame
    assert "for(let py=134;py<510;py+=24)" in preview

    # Coastal baseline removed, Cobalt wave confined to the outside bottom edge.
    assert "c.line(80,52,220,52)" not in pdf_frame
    assert "M80 544 L220 544" not in preview
    assert "p.moveTo(0,16)" in pdf_frame
    assert "M0 579 C130 591 240 576 370 585" in preview

    # Teal Arch must occupy the same top header band in PDF and browser preview.
    assert "c.arc(PAGE_W/2-96, 465, PAGE_W/2+96, 583, 0, 180)" in pdf_frame
    assert "M325 71 A96 59 0 0 1 517 71" in preview
    assert "c.arc(PAGE_W/2-96, PAGE_H-122" not in pdf_frame
    assert "M325 473 A96 96" not in preview

    # The QR label remains absent and no old backing-card treatment returns.
    assert "SCAN TO VERIFY" not in preview
    assert "SCAN TO VERIFY" not in pdf_frame

def test_footer_rows_have_small_template_specific_inset_from_lower_border():
    import certificate_renderer as renderer
    root = Path(__file__).resolve().parents[1]
    preview = (root / "static" / "app.js").read_text(encoding="utf-8")

    expected = {
        "classic": 50, "modern": 48, "emerald": 50, "midnight": 52,
        "royal": 50, "burgundy": 48, "skyline": 38, "minimal": 48,
        "academic_blueprint": 46, "heritage_seal": 50, "teal_arch": 43,
        "copper_ledger": 39, "ivory_ribbon": 42, "crimson_sash": 51,
        "cobalt_wave": 39, "sage_garden": 51, "charcoal_gold": 49,
        "coastal": 38, "geometric": 48, "monochrome": 56,
    }
    assert renderer.FOOTER_TEXT_Y_BY_TEMPLATE == expected
    assert set(expected) == set(renderer.TEMPLATES)
    for template, baseline in expected.items():
        # Footer baselines remain consistent while lower frame decoration stays
        # outside the metadata and verification-code areas.
        assert 0 < renderer.footer_text_y(template) <= 56
        assert renderer.footer_text_y(template) == baseline
    assert "const footerBaselines=" in preview
    assert "const footerY=595-(footerBaselines[tpl]??50)" in preview
    assert "footer.idX,footerY" in preview


def test_public_verifier_uses_the_simple_institutional_responsive_ui():
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    page = (root / "templates" / "public_verify.html").read_text(encoding="utf-8")
    css = (root / "static" / "public-verify.css").read_text(encoding="utf-8")

    assert "public-verify.css" in page
    assert "responsive-layout.css" in page
    assert 'name="viewport"' in page

    # The public verifier must no longer use the old glass/gradient treatment.
    assert "radial-gradient" not in css
    assert "linear-gradient" not in css
    assert "backdrop-filter" not in css
    assert "box-shadow: none" in css
    assert "width: min(920px, 100%)" in css

    # Keep the search, valid/invalid states and all record fields in the page.
    for phrase in (
        "certificate_id",
        "Certificate Verified",
        "Certificate Record Found",
        "Certificate Not Found",
        "Certificate ID",
        "Roll Number",
        "Authenticity:",
    ):
        assert phrase in page

    # Narrow layouts must stack search controls and verification fields.
    assert "@media (max-width: 640px)" in css
    assert "grid-template-columns: minmax(0, 1fr)" in css
