# Prividium Core: who can read a payment?

Local test, 23 December 2026. Alice makes a payment to Bob through the Prividium proxy. Who can read it?

## Setup
- Prividium Core `4f1347d8b42928777afad8902300037e3fbf54e5` (Apache 2.0), `TARGET_CHAIN_TYPE=besu`
- Besu 26.11.3, one QBFT validator, Java 25; Postgres 16; Node 22; wallet (SIWE) login
- Two payments: a **note record** (a contract call `recordPayment(bob, 425, "invoice 42 secret note")`; the test contract is a single STOP, so no funds move and no events are emitted) and a **plain transfer** of 425 wei to Bob.

## Results
| Reader | Note record | Plain transfer | Alice's balance |
|---|---|---|---|
| Alice (sender) | Read | Read | Read |
| Bob | Not returned | Read | Refused |
| Carol (unrelated) | Not returned | Not returned | Refused |
| Anonymous | Refused | Refused | Refused |
| Admin | Read | Read | Read |
| Auditor, no extra role | Not returned | Not returned | Refused |
| Auditor, `rpc_read_eth_getTransactionByHash` | Read | Read | Refused |
| Auditor, `full_read_access` | Read | Read | Refused |
| Auditor, role removed (same session) | Not returned | Not returned | Refused |
| Anyone, directly to the Besu node | Read | Read | Read |

Also observed: the proxy refused a native transfer carrying input data, and refused the contract call until the contract was registered and given a permission.

Bob is the named payee of the note record but not the sender or the contract, so the proxy did not return it to him. A contract with events and event permissions could behave differently; this was not tested.

## Limits
- The ZKsync OS path, where the sequencer also checks permissions, was **not** tested. No proofs or Ethereum settlement.
- Transaction reads used `eth_getTransactionByHash` with a known hash. Blocks, logs, the block explorer and disclosure methods were not tested.
- Direct node access assumes the node RPC is reachable. A deployment should block it.
- One machine, throwaway keys, no performance measurements.

## Steps to reproduce
Ubuntu 24.04. From this folder:

```bash
sudo apt install -y openjdk-25-jre-headless postgresql curl python3-pip
pip install eth-account --break-system-packages
# install Node 22 first, then:
npm i -g pnpm@10.28.1
sudo service postgresql start
sudo -u postgres psql -c "create user canton password 'canton' superuser"   # test-only account
curl -L https://github.com/hyperledger/besu/releases/download/26.11.3/besu-26.11.3.tar.gz | tar xz
git clone https://github.com/matter-labs/prividium-core.git
cd prividium-core && git checkout 4f1347d && pnpm install --frozen-lockfile
pnpm build || true            # api-types fails without an OpenAPI spec; not needed here
(cd packages/prividium-sdk && pnpm build)
cd ..
export PGPASSWORD=canton
createdb -h 127.0.0.1 -U canton prividium_test   # use a new, empty database for each run
JAVA_HOME=/usr/lib/jvm/java-25-openjdk-amd64 BESU=$PWD/besu-26.11.3/bin/besu CORE=$PWD/prividium-core python3 test.py | tee results.txt
```

These steps were written from the commands used; they have not been replayed on a clean machine. Raw output: `results.txt`.
