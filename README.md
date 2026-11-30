# Finance

Screens investments with Yahoo Finance data and publishes the ETFs on SKAT's positive list,
grouped by focus area.

**Live page: [jensmunkhansen.github.io/Finance](https://jensmunkhansen.github.io/Finance/)**

## Setup

```sh
pip install -r requirements.txt
```

## Scripts

| Script | What it does |
| --- | --- |
| `build_universe.py` | Finds candidate ETFs, funds and shares and adds new ones to `instruments.csv`. |
| `fetch_investments.py` | Fetches prices and fund details for `instruments.csv` and `watchlist.csv`, writes `investments.csv`. |
| `skat_list.py` | Builds `skat_list.html`, `.csv` and `.xlsx` from `investments.csv`. No network. |
| `lookup.py` | Looks up single tickers or ISINs, e.g. `python lookup.py NOVO-B.CO`. |
| `refresh.sh` | Fetch, rebuild, commit `investments.csv` and push. |
| `timer.sh` | Runs `refresh.sh` monthly; see below. |

Everything fetched from Yahoo is kept in `finance.db`, which is not in the repo. A first
run without it takes a couple of hours because the requests are paced.

## The published page

Every push to `main` rebuilds the page from the committed `investments.csv`
(`.github/workflows/pages.yml`). So the page gets new prices when `refresh.sh` pushes.

## Monthly refresh

A systemd user timer on your own machine runs `refresh.sh` on the 1st of each month at
about 09:00. If the machine was off then, it runs at the next login.

```sh
./timer.sh on       # install and switch on
./timer.sh off      # switch off
./timer.sh run      # run a refresh now and show its output
./timer.sh status   # is it on, when is the next run, how did the last run go
./timer.sh log      # output of earlier runs
```

Run `./timer.sh on` from the Python environment that has the packages installed; the
timer uses that `python3`.

### Files outside the repo

`./timer.sh on` writes two files to `~/.config/systemd/user/`. They hold paths specific
to the machine, which is why they are not in the repo. To set them up by hand, create
them with your own paths in the `Environment` and `ExecStart` lines:

`finance-refresh.service`

```ini
[Unit]
Description=Refresh Finance data and push to GitHub (updates the Pages site)
Wants=network-online.target
After=network-online.target

[Service]
Type=oneshot
Environment=PATH=/home/you/Environments/py313/bin:/usr/local/bin:/usr/bin:/bin
ExecStart=/home/you/github/Finance/refresh.sh
```

`finance-refresh.timer`

```ini
[Unit]
Description=Monthly Finance data refresh

[Timer]
OnCalendar=*-*-01 09:00
Persistent=true
RandomizedDelaySec=10min

[Install]
WantedBy=timers.target
```

Then switch the timer on:

```sh
systemctl --user daemon-reload
systemctl --user enable --now finance-refresh.timer
```

The timer only runs while you are logged in. To let it run without a login:

```sh
sudo loginctl enable-linger "$USER"
```

The push uses your SSH key, so the key must be registered with GitHub and have no
passphrase (or be loaded in an agent the timer can reach).
