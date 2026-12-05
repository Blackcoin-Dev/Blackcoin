"""Reproduce a Gold Rush claim payout, deposit and withdrawal with Blackcoin Core 30.1.7.

Run: python3 EXCHANGE_UNLOCK_REGTEST_30_1_7.py /path/to/blackcoind
A blackcoin-qt executable works on a desktop. Uses only a new local regtest
directory, disposable keys and zero peers. Prints a JSON receipt to stdout.
"""
import argparse
import base64
import http.client
import json
from pathlib import Path
import socket
import subprocess
import tempfile
import time


def require(condition, description):
    if not condition:
        raise RuntimeError(description)


class RpcError(Exception):
    def __init__(self, error):
        self.code = error["code"]
        super().__init__(error["message"])


def exercise(call, directory):
    build = call("getnetworkinfo")["subversion"]
    require(build == "/Blackcoin:30.1.7/", f"Expected v30.1.7, found {build}")
    require(call("getblockchaininfo")["chain"] == "regtest", "Expected regtest")
    require(call("getconnectioncount") == 0, "Expected an isolated node")
    for wallet in ("sender", "receiver", "miner"):
        call("createwallet", wallet)
        call("staking", False, wallet=wallet)

    filler = call("getnewaddress", "", "legacy", wallet="miner")
    fee = call("getnewaddress", "", "legacy", wallet="miner")
    sender = call("getnewquantumaddress", wallet="sender")["address"]
    receiver = call("getnewquantumaddress", wallet="receiver")["address"]
    miner = call("getnewquantumaddress", wallet="miner")["address"]
    for wallet in ("sender", "receiver", "miner"):
        call("backupwallet", str(directory / (wallet + ".backup")), wallet=wallet)

    call("setmocktime", (int(time.time()) & ~15) + 16)
    call("generatetoaddress", 16, filler)
    call("generatetoaddress", 15, fee)
    tip_time = call("getblockheader", call("getbestblockhash"))["time"]
    mock_time = (tip_time & ~15) + 16
    call("setmocktime", mock_time)
    claim = call("sendshadowpowclaim", fee, sender, 500000, wallet="miner")["txid"]
    require(claim in call("getrawmempool"), "Claim missing from regtest mempool")
    inputs = [
        {"txid": u["txid"], "vout": u["vout"]}
        for u in call("listunspent", 1, 9999999, wallet="miner")
    ]
    for _ in range(1000):
        mock_time += 16
        call("setmocktime", mock_time)
        kernel = call("checkkernel", inputs, wallet="miner")
        if kernel["found"]:
            break
    else:
        raise RuntimeError("Could not find regtest staking kernel")

    kernel_time = kernel["kernel"]["time"]
    call("setmocktime", kernel_time - 16)
    call("staking", True, wallet="miner")
    try:
        call("setmocktime", kernel_time)
        deadline = time.monotonic() + 25
        while call("getblockcount") == 31 and time.monotonic() < deadline:
            time.sleep(0.125)
    finally:
        call("staking", False, wallet="miner")
    block = call("getblock", call("getbestblockhash"), 2)
    require(claim in [tx["txid"] for tx in block["tx"][2:]], "Claim missing from staking block")
    for _ in range(144 - call("getblockcount")):
        mock_time += 16
        call("setmocktime", mock_time)
        call("generatetoaddress", 1, filler)

    rewards = call("listunspent", 1, 9999999, [sender], wallet="sender")
    require(len(rewards) == 1, "Expected exactly one mature reward")
    outpoint = {field: rewards[0][field] for field in ("txid", "vout")}
    status = call("getmigrationstatus", wallet="sender")
    require(status["phase"] == "gold_rush" and status["goldrush_reward_outputs_needing_move"] == 1,
            "Expected one phase-locked reward")
    payment = {"address": receiver, "amount": 2, "change_address": sender}
    try:
        call("sendtoaddress", named=payment, wallet="sender")
    except RpcError as error:
        require(error.code == -6 and "Gold" in str(error), f"Unexpected rejection: {error}")
        rejection = str(error)
    else:
        raise RuntimeError("Payment succeeded before the expected unlock")
    require(not call("getrawmempool"), "Rejected payment entered mempool")
    call("generatetoaddress", 1, filler)
    status = call("getmigrationstatus", wallet="sender")
    require(status["phase"] == "migration" and status["goldrush_reward_outputs_needing_move"] == 0,
            "Expected the next block to use Migration rules")

    deposit = call("sendtoaddress", named=payment, wallet="sender")
    spend = call("getrawtransaction", deposit, True)
    require(any(all(v.get(k) == n for k, n in outpoint.items()) for v in spend["vin"]),
            "Payment used a different input")
    deposit_block = call("generatetoaddress", 1, miner)[0]
    receipt = call("gettransaction", deposit, wallet="receiver")
    require(receipt["blockhash"] == deposit_block and receipt["confirmations"] == 1,
            "Receiver did not confirm the deposit")
    outputs = [row for row in receipt["details"] if row["category"] == "receive"
               and row["address"] == receiver and row["amount"] == 2]
    require(len(outputs) == 1, "Expected one deposit output of two test coins")
    withdrawal = call("sendtoaddress", wallet="receiver",
                      named={"address": sender, "amount": 1, "change_address": receiver})
    return_block = call("generatetoaddress", 1, miner)[0]
    returned = call("gettransaction", withdrawal, wallet="sender")
    require(returned["confirmations"] == 1 and returned["blockhash"] == return_block
            and any(x["category"] == "receive" and x.get("address") == sender and x["amount"] == 1
                    for x in returned["details"]), "Origin wallet did not receive the return")
    return {"build": build, "chain": "regtest", "peers": call("getconnectioncount"),
            "claim": claim, "reward_outpoint": outpoint, "pre_unlock_rejection": rejection,
            "deposit": {"txid": deposit, "vout": outputs[0]["vout"], "amount": 2,
                        "block": deposit_block, "height": call("getblockheader", deposit_block)["height"]},
            "return": {"txid": withdrawal, "amount": 1, "block": return_block,
                       "height": call("getblockheader", return_block)["height"]}}


def run(binary, directory):
    with socket.socket() as port_selector:
        port_selector.bind(("127.0.0.1", 0))
        port = port_selector.getsockname()[1]

    def call(method, *params, wallet=None, named=None):
        token = base64.b64encode((directory / "regtest/.cookie").read_bytes().strip()).decode()
        connection = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
        try:
            connection.request("POST", "/wallet/" + wallet if wallet else "/",
                               json.dumps({"id": 1, "method": method,
                                           "params": params if named is None else named}),
                               {"Authorization": "Basic " + token, "Content-Type": "application/json"})
            result = json.load(connection.getresponse())
        finally:
            connection.close()
        if result["error"]:
            raise RpcError(result["error"])
        return result["result"]

    args = [str(binary), "-regtest", f"-datadir={directory}", f"-rpcport={port}",
            "-rpcbind=127.0.0.1", "-rpcallowip=127.0.0.1", "-listen=0", "-networkactive=0",
            "-dnsseed=0", "-discover=0", "-listenonion=0", "-server=1", "-txindex=1",
            "-staketimio=50", "-shadowwhitelistheight=1", "-shadowgoldrushstartheight=2",
            "-shadowgoldrushendheight=145", "-qqgoldrushendheight=145", "-qqmigrationendheight=220",
            "-vbparams=taproot:-2:0"]
    if "qt" in binary.name.lower():
        args.append("-min")
    with (directory / "node.log").open("wb") as log:
        node = subprocess.Popen(args, stdout=log, stderr=log)
        try:
            deadline = time.monotonic() + 30
            while time.monotonic() < deadline:
                require(node.poll() is None, "Regtest node exited during startup")
                try:
                    height = call("getblockcount")
                except (OSError, RpcError):
                    time.sleep(0.2)
                    continue
                require(height == 0, "Expected a fresh chain")
                break
            else:
                raise RuntimeError("Regtest RPC did not start")
            return exercise(call, directory)
        finally:
            if node.poll() is None:
                try:
                    call("stop")
                except (OSError, ValueError, RpcError):
                    node.terminate()
                try:
                    node.wait(timeout=20)
                except subprocess.TimeoutExpired:
                    node.kill()
                    node.wait()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    with tempfile.TemporaryDirectory(prefix="blackcoin-exchange-regtest-") as temp:
        print(json.dumps(run(parser.parse_args().binary.resolve(strict=True), Path(temp)), indent=2))
