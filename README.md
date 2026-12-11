# Evrmore Solo Pool

![Evrmore Solo Pool](evrpool/static/pool-banner.jpg)

A solo mining pool for [Evrmore](https://github.com/EvrmoreOrg/Evrmore) (EVR) on your own node: a stratum server for EvrProgPoW GPU miners and a page that shows them. Each miner logs in with its own Evrmore address, and a block it finds pays that address the reward, less the 10% miner dev fund that every Evrmore block pays. It is the app behind the Evrmore Solo Pool for umbrelOS, and runs anywhere next to an Evrmore Core mainnet node.

The pool checks every share itself and sets each miner's difficulty (vardiff), so the page shows real hashrates, shares and best shares rather than what miners report.

## How it works

- Each connection gets its own header for each job: the coinbase pays the connection's address and carries its extranonce, and miners also start each nonce with that extranonce.
- Miners speak stratum as KAWPOW miners do: `mining.notify` sends the header hash, the epoch's seed hash and the share target; `mining.submit` returns the nonce and the mix hash.
- A share is checked by its final hash, which follows from the header hash, nonce and mix hash with two keccak-f800 rounds and needs no DAG. The node checks the mix hash in full when the pool submits a block.
- The coinbase pays the dev fund the node's block template asks for (`coinbasetxn.minerdevfund`) and carries the template's witness commitment.

The hashing was checked against Evrmore Core 1.1.0: the genesis block hash and mainnet block 2,000,000 (see `tests/test_units.py`).

EvrProgPoW is used only on mainnet; Evrmore's testnet and regtest mine with SHA256d, so the pool runs on mainnet only.

## Run it

```sh
docker run -d -p 54321:54321 -p 3000:3000 -v evr-pool:/data \
  -e RPC_HOST=evrmore-node -e RPC_USER=evrmore -e RPC_PASS=change-me \
  ghcr.io/cdonnachie/evrmore-solo-pool:1.0.0
```

Point miners at `stratum+tcp://HOST:54321` with the username `EVR_ADDRESS.worker`. The password is ignored, except that `d=2` asks for a starting difficulty of 2.

| Variable | Default | |
|---|---|---|
| `RPC_HOST`, `RPC_PORT` | `127.0.0.1`, `8819` | The node's RPC |
| `RPC_USER`, `RPC_PASS` | | Its credentials |
| `STRATUM_PORT` | `54321` | Port miners connect to |
| `STRATUM_PUBLIC_PORT` | `STRATUM_PORT` | Port the page tells miners to use, when it is mapped to another |
| `WEB_PORT` | `3000` | The page |
| `START_DIFFICULTY` | `0.5` | Difficulty a new miner starts at, until changed on the page |
| `MIN_DIFFICULTY` | `0.0001` | Lowest difficulty vardiff goes to |
| `NTIME_ROLL` | `60` | Seconds between new jobs for the same block |
| `MAX_TXS` | `10000` | Transactions taken from a template at most |
| `TRUSTED_PROXY` | | Hosts allowed to save settings; `gateway` means the container's default gateway |
| `DATA_DIR` | `/data` | Blocks found, best shares, worker totals, chart history and settings |

Difficulty here is relative to Bitcoin's difficulty 1, as the node's own difficulty is: difficulty 1 is 2^32 hashes on average.

The page has no login of its own. Run it behind one (umbrelOS puts its login in front of every app) or only on a network you trust. The Settings tab sets the name written into each block's coinbase (`/evrmore-solo/NAME/`) and the starting difficulty; changes apply without a restart.

## Tests

```sh
pip install -r requirements.txt
python -m unittest discover -s tests -v
```

## Licence

MIT, see [LICENSE](LICENSE). The pool is a port of the Radiant Solo Pool. The Inter font in `evrpool/static/fonts` is under the SIL Open Font License. The pool icon and banner in `evrpool/static/` (`pool-icon.png`, `pool-banner.jpg`) are Evrmore Solo Pool artwork.
