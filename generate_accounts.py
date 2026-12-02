import requests
import os
import time
import re
import random
import string
import csv
import threading
import argparse
from faker import Faker

import megacmd

fake = Faker()

LINK_RE = re.compile(r"https://mega\.nz/[^\s)\"'<>]+")

_csv_lock = threading.Lock()

def check_limit(value):
    ivalue = int(value)
    if ivalue <= 8:
        return ivalue
    else:
        raise argparse.ArgumentTypeError(f"You cannot use more than 8 threads.")

parser = argparse.ArgumentParser(description="Create New Mega Accounts")
parser.add_argument(
    "-n",
    "--number",
    type=int,
    default=3,
    help="Number of accounts to create",
)
parser.add_argument(
    "-t",
    "--threads",
    type=check_limit,
    default=None,
    help="Number of threads to use for concurrent account creation",
)
parser.add_argument(
    "-p",
    "--password",
    type=str,
    default=None,
    help="Password to use for all accounts",
)
args = parser.parse_args()


def get_random_string(length):
    letters = string.ascii_lowercase + string.ascii_uppercase + string.digits
    return "".join(random.choice(letters) for _ in range(length))


class MailGwProvider:
    name = "mailgw.com"
    API_URL = "https://api.mail.gw"
    
    def generate_mail(self):
        password = get_random_string(12)
        try:
            domains = requests.get(f"{self.API_URL}/domains", timeout=10).json().get("hydra:member", [])
            domain = random.choice(domains)["domain"]
            address = f"{get_random_string(10)}@{domain}"
            resp = self._post(f"{self.API_URL}/accounts", {"address": address, "password": password})
            if resp.status_code == 201:
                data = resp.json()
                # The server lowercases the address; use its canonical form or
                # the token request will be rejected as invalid credentials.
                self.email = data.get("address", address)
                self.email_id = data["id"]
                self.email_password = password

                # mail.tm sometimes answers the token request with 401 when
                # it is still throttling, so give it a moment and retry.
                token_resp = self._post(
                    f"{self.API_URL}/token",
                    {"address": self.email, "password": password},
                    retry_status=(401, 429, 500, 502, 503),
                )
                if token_resp.status_code != 200:
                    raise RuntimeError(
                        f"token request failed ({token_resp.status_code}): {token_resp.text[:200]}"
                    )
                self.token = token_resp.json()["token"]
                return True
        except Exception as e:
            print(f"\n  {self.name}: {type(e).__name__}: {e}")
            return False
        return False

    def _post(self, url, payload, retry_status=(429, 500, 502, 503)):
        # The public API rate-limits aggressively, so back off and retry.
        for attempt in range(5):
            resp = requests.post(url, json=payload, timeout=10)
            if resp.status_code not in retry_status:
                return resp
            time.sleep(5 * (attempt + 1))
        return resp

    def get_messages(self):
        try:
            headers = {"Authorization": f"Bearer {self.token}"}
            msgs = requests.get(f"{self.API_URL}/messages", headers=headers, timeout=10).json().get("hydra:member", [])
            if not msgs: return []
            class Msg: pass
            found = []
            for msg in msgs:
                msg_data = requests.get(f"{self.API_URL}/messages/{msg['id']}", headers=headers, timeout=10).json()
                m = Msg()
                m.subject = msg_data["subject"]
                m.text = msg_data.get("text", msg_data.get("html", ""))
                found.append(m)
            return found
        except Exception:
            return []

class MailTmProvider(MailGwProvider):
    name = "mail.tm"
    API_URL = "https://api.mail.tm"

class OneSecMailProvider:
    name = "1secmail.com"
    
    def generate_mail(self):
        try:
            domains = requests.get("https://www.1secmail.com/api/v1/?action=getDomainList", timeout=10).json()
            self.domain = random.choice(domains)
            self.login = get_random_string(10)
            self.email = f"{self.login}@{self.domain}"
            self.email_id = ""
            self.email_password = ""
            return True
        except Exception:
            return False

    def get_messages(self):
        try:
            resp = requests.get(f"https://www.1secmail.com/api/v1/?action=getMessages&login={self.login}&domain={self.domain}", timeout=10).json()
            if not resp: return []
            msg_id = resp[0]['id']
            msg_resp = requests.get(f"https://www.1secmail.com/api/v1/?action=readMessage&login={self.login}&domain={self.domain}&id={msg_id}", timeout=10).json()
            class Msg: pass
            m = Msg()
            m.subject = msg_resp['subject']
            m.text = msg_resp.get('textBody', msg_resp.get('htmlBody', ''))
            return [m]
        except Exception:
            return []

class MegaAccount:
    def __init__(self, name, password):
        self.name = name
        self.password = password

    def generate_mail(self):
        providers = [OneSecMailProvider, MailTmProvider, MailGwProvider]
        random.shuffle(providers)
        
        self.provider = None
        for Provider in providers:
            for i in range(2):
                p = Provider()
                if p.generate_mail():
                    self.provider = p
                    break
                time.sleep(2)
            if self.provider:
                break
                
        if not self.provider:
            print("\nCould not get temp account. You are most likely blocked from all providers.")
            print("Please wait a few minutes or change your IP.")
            exit()

        self.email = self.provider.email
        self.email_id = self.provider.email_id
        self.email_password = self.provider.email_password

    def get_mail(self):
        try:
            msgs = self.provider.get_messages()
            if msgs: return msgs[0]
        except Exception:
            pass
        return None

    def find_verification_link(self):
        for message in self.provider.get_messages():
            if "verification" not in (message.subject or "").lower():
                continue
            match = LINK_RE.search(message.text or "")
            if match:
                return match.group(0)
        return None

    def register(self):
        self.generate_mail()

        print(f"\r> [{self.email}]: Registering account...", end="\033[K", flush=True)
        registration = megacmd.signup(self.email, self.password, self.name)
        if registration.returncode != 0:
            raise RuntimeError(
                f"Signup failed for {self.email}: {megacmd.error_of(registration)}"
            )

        return self.email

    def verify(self):
        link = None
        for i in range(10):
            link = self.find_verification_link()
            if link:
                break
            print(
                f"\r> [{self.email}]: Waiting for verification email... ({i+1} of 10)",
                end="\033[K",
                flush=True,
            )
            time.sleep(5)

        if link is None:
            raise RuntimeError(
                f"No verification email arrived for {self.email}."
            )

        verification = megacmd.confirm(link, self.email, self.password)
        if verification.returncode != 0:
            raise RuntimeError(
                f"Confirmation failed for {self.email}: {megacmd.error_of(verification)}"
            )

        print(f"\r> [{self.email}] Successfully registered and verified.", end="\033[K", flush=True)
        print(f"\n{self.email} - {self.password}")

        with _csv_lock:
            with open("accounts.csv", "a", newline='') as csvfile:
                csvwriter = csv.writer(csvfile)
                csvwriter.writerow([self.email, self.password, self.email_password, self.email_id, "-"])


def new_account():
    if args.password is None:
        password = get_random_string(random.randint(8, 14))
    else:
        password = args.password
    acc = MegaAccount(fake.name(), password)
    try:
        email = acc.register()
        print(f"\r> [{email}]: Registered. Waiting for verification email...", end="\033[K", flush=True)
        acc.verify()
    except Exception as e:
        print(f"\r> [{acc.email if hasattr(acc, 'email') else '?'}]: FAILED - {e}", end="\033[K\n", flush=True)


if __name__ == "__main__":
    if not os.path.exists("accounts.csv"):
        with open("accounts.csv", "w") as csvfile:
            csvwriter = csv.writer(csvfile)
            csvwriter.writerow(["Email", "MEGA Password", "Mail.tm Password", "Mail.tm ID", "Purpose"])
    with open("accounts.csv") as csvfile:
        csvreader = csv.reader(csvfile)
        if next(csvreader) != ["Email", "MEGA Password", "Mail.tm Password", "Mail.tm ID", "Purpose"]:
            print("CSV file is not in the correct format. Please use the convert_csv.py script to convert it.")
            exit()

    if args.threads:
        print(f"Generating {args.number} accounts using {args.threads} threads.")
        queue = list(range(args.number))
        queue_lock = threading.Lock()

        def worker():
            while True:
                with queue_lock:
                    if not queue:
                        return
                    queue.pop()

                new_account()

        threads = [threading.Thread(target=worker) for _ in range(args.threads)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
    else:
        print(f"Generating {args.number} accounts.")
        for _ in range(args.number):
            new_account()

