import csv
import time

import megacmd


def main():
    with open("accounts.csv") as csvfile:
        csvreader = csv.reader(csvfile)
        for row in csvreader:
            if not row or row[0] == "Email":
                continue

            time.sleep(1)

            email = row[0].strip()
            password = row[1].strip()

            # MEGAcmd keeps a single session; log out any previous one first
            megacmd.logout()

            login = megacmd.login(email, password)
            if login.returncode == 0:
                ls = megacmd.ls("/")
                if ls.returncode == 0:
                    print(f"\r> [{email}]: Successfully logged in", end="\033[K\n", flush=True)
                else:
                    error_msg = megacmd.error_of(ls)
                    print(f"\r> [{email}]: ERROR - {error_msg}", end="\033[K\n", flush=True)
            else:
                error_msg = megacmd.error_of(login)
                print(f"\r> [{email}]: ERROR - {error_msg}", end="\033[K\n", flush=True)


if __name__ == "__main__":
    main()
