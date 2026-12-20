"""Local mock employer sites for end-to-end tests. Host header picks the scenario:
localhost   -> must create account + email code, then Greenhouse-like form
127.0.0.2   -> account already exists (server-side), sign in with the shared password
127.0.0.3   -> CAPTCHA on the form
127.0.0.4   -> posting closed
"""
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs

STATE = {"otp": "", "registered": {"127.0.0.2": ("test.agent@example.com", "TestPw!123")}, "submissions": [], "signups": []}
PAGE = "<html><head><title>Careers</title></head><body>{}</body></html>"

FORM = """<h1>Product Manager</h1><p>Apply for this role.</p>
<form method="post" action="/apply" enctype="multipart/form-data">
 {captcha}
 <div class="field"><label for="fn">First Name *</label><input id="fn" name="first_name" required></div>
 <div class="field"><label for="ln">Last Name *</label><input id="ln" name="last_name" required></div>
 <div class="field"><label for="em">Email *</label><input id="em" type="email" name="email" required></div>
 <div class="field"><label for="ph">Phone</label><input id="ph" name="phone"></div>
 <div class="field"><label for="cv">Resume/CV *</label><input id="cv" type="file" name="resume" required></div>
 <div class="field"><label for="li">LinkedIn Profile</label><input id="li" name="linkedin"></div>
 <div class="field"><label for="sp">Will you now or in the future require visa sponsorship? *</label>
   <select id="sp" name="sponsor" required><option value="">Select</option><option>Yes</option><option>No</option></select></div>
 <div class="field"><label for="ge">Gender</label><select id="ge" name="gender"><option value="">Select</option><option>Male</option><option>Female</option><option>Decline to self-identify</option></select></div>
 <div class="field"><label for="why">Why do you want to work here? *</label><textarea id="why" name="why" required></textarea></div>
 <div class="field"><label for="ok"><input id="ok" type="checkbox" name="consent" required> I agree to the privacy policy and data processing *</label></div>
 <button type="submit">Submit Application</button>
</form>"""


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    @property
    def host(self):
        return self.headers.get("Host", "").split(":")[0]

    def logged_in(self):
        return f"sess_{self.host}=1" in (self.headers.get("Cookie") or "")

    def send(self, body, code=200, cookie=None, loc=None):
        self.send_response(code)
        if loc:
            self.send_header("Location", loc)
        if cookie:
            self.send_header("Set-Cookie", cookie)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        self.wfile.write(body.encode())

    def do_GET(self):
        if self.path == "/_otp":
            return self.send(STATE["otp"])
        if self.path.startswith("/signup"):
            return self.send(PAGE.format('<h2>Create your account</h2><form method="post" action="/signup"><label>Email<input type="email" name="email"></label>'
                '<label>Password<input type="password" name="password"></label><label>Confirm password<input type="password" name="password2"></label>'
                '<label><input type="checkbox" name="terms"> I agree to the terms and privacy policy</label><button type="submit">Create account</button></form>'))
        if self.path.startswith("/login"):
            return self.send(PAGE.format('<h2>Sign in</h2><form method="post" action="/login"><label>Email<input type="email" name="email"></label>'
                '<label>Password<input type="password" name="password"></label><button type="submit">Sign in</button></form>'))
        if self.path.startswith("/job/"):
            if self.host == "127.0.0.4":
                return self.send(PAGE.format("<h1>Product Manager</h1><p>This job is no longer available.</p>"))
            if not self.logged_in() and self.host in ("localhost", "127.0.0.2"):
                return self.send(PAGE.format('<h1>Product Manager</h1><p>Sign in or create an account to apply.</p><a href="/login">Sign in</a> <a href="/signup">Create account</a>'))
            cap = ""
            if self.host == "127.0.0.3":
                cap = '<iframe src="https://www.google.com/recaptcha/api2/anchor?k=1" width="304" height="78"></iframe>'
            elif self.host == "127.0.0.5":
                cap = '<div class="grecaptcha-badge" style="width:256px;height:60px;position:fixed;bottom:14px;right:0"><iframe src="https://www.google.com/recaptcha/api2/anchor?v3" width="256" height="60"></iframe></div>'
            return self.send(PAGE.format(FORM.format(captcha=cap)))
        self.send("not found", 404)

    def do_POST(self):
        n = int(self.headers.get("Content-Length", 0)); raw = self.rfile.read(n)
        ctype = self.headers.get("Content-Type", "")
        form = {k: v[0] for k, v in parse_qs(raw.decode(errors="ignore")).items()} if "urlencoded" in ctype else {}
        if self.path == "/signup":
            email, pw = form.get("email", ""), form.get("password", "")
            if self.host in STATE["registered"]:
                return self.send(PAGE.format('<p>An account with this email already exists.</p><a href="/login">Sign in</a>'))
            STATE["pending"] = (self.host, email, pw); STATE["otp"] = "482913"; STATE["signups"].append(email)
            return self.send(PAGE.format('<h2>Verify your email</h2><p>We\'ve sent a verification code to your email.</p>'
                '<form method="post" action="/verify"><input name="code" autocomplete="one-time-code"><button type="submit">Verify</button></form>'))
        if self.path == "/verify":
            if form.get("code") == STATE["otp"]:
                h, e, p = STATE["pending"]; STATE["registered"][h] = (e, p)
                return self.send("", 302, cookie=f"sess_{self.host}=1; Path=/", loc="/job/1")
            return self.send(PAGE.format("<p>Invalid code</p>"))
        if self.path == "/login":
            if STATE["registered"].get(self.host) == (form.get("email"), form.get("password")):
                return self.send("", 302, cookie=f"sess_{self.host}=1; Path=/", loc="/job/1")
            return self.send(PAGE.format("<p>Incorrect email or password. Forgot password?</p><form method=post action=/login><input type=email name=email><input type=password name=password><button>Sign in</button></form>"))
        if self.path == "/apply":
            import email
            msg = email.message_from_bytes(b"Content-Type: " + ctype.encode() + b"\r\n\r\n" + raw)
            fields = {}
            for part in msg.get_payload():
                nm = part.get_param("name", header="content-disposition")
                fields[nm] = "<file %s>" % part.get_filename() if part.get_filename() else part.get_payload(decode=True).decode(errors="ignore")
            STATE["submissions"].append({"host": self.host, "has_resume": str(fields.get("resume", "")).endswith(".docx>"), "fields": fields})
            return self.send(PAGE.format("<h1>Thank you for applying!</h1><p>Your application has been submitted.</p>"))
        self.send("not found", 404)


def start(port=0):
    srv = ThreadingHTTPServer(("0.0.0.0", port), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, srv.server_address[1]
