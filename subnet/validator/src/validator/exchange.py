"""Exchange independently approved signatures and public recovery evidence."""

import asyncio
import time
from contextlib import contextmanager
from http.server import ThreadingHTTPServer
from threading import Thread

from alken.chain.evidence import (
    Pending,
    digest,
    eligible_batches,
    encode,
    hash32,
    last_commitments,
    prepare_batch,
)
from alken.chain.node import pack_batch, retain_reveal
from alken.chain.peer import handler, request
from alken.chain.signing import sign, verify


class Exchange:
    def __init__(self, signer, peers, store, archive, *, send=request, clock=time.time):
        self.signer = signer
        self.address = signer.ss58_address
        self.peers = peers
        self.store = store
        self.archive = archive
        self.send = send
        self.clock = clock
        self.window = None

    @contextmanager
    def serve(self, bind, port):
        with ThreadingHTTPServer(
            (bind, port), handler(self.signer, self.dispatch, self.store)
        ) as server:
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                yield
            finally:
                server.shutdown()
                thread.join()

    def open(self, ctx, events):
        self.window = ctx, last_commitments(ctx, events)

    def dispatch(self, method, path, body, caller):
        if method == "POST" and path == "/v1/reveal":
            if not self.window:
                raise Pending("no open reveal window")
            ctx, commits = self.window
            if not ctx.commit_at <= self.clock() < ctx.reveal_at:
                raise Pending("outside reveal window")
            if not isinstance(body, dict) or body.get("hotkey") != caller:
                raise ValueError("unexpected miner")
            return {"digest": retain_reveal(self.store, ctx, commits, body)}
        if method == "POST" and path == "/v1/signatures" and caller in self.peers:
            if not isinstance(body, list) or len(body) > 128 or not all(map(hash32, body)):
                raise ValueError("invalid signature request")
            result = {}
            for ref in body:
                payload = self.store.choice(["approved", self.address, ref])
                if payload is not None:
                    result[ref] = sign(self.signer, encode(payload))
            return result
        prefix, _, ref = path.rpartition("/")
        if method == "GET" and hash32(ref):
            if prefix == "/v1/batch":
                header = self.store.choice(["served-receipt", ref])
                if header is not None:
                    return pack_batch(self.store, header)
            if prefix == "/v1/manifest" and self.store.choice(["served-manifest", ref]):
                return self.store.get(ref)
            if (
                prefix == "/v1/source"
                and caller in self.peers
                and self.store.choice(["served-source", ref])
            ):
                return self.store.get(ref)
        raise LookupError("unknown resource")

    async def responses(self, addresses, path, body=None):
        for peer in sorted((set(addresses) & self.peers.keys()) - {self.address}):
            try:
                result = await asyncio.to_thread(
                    self.send, self.peers[peer], path, self.signer, peer, body=body
                )
            except (OSError, ValueError, Pending, LookupError, TypeError):
                continue
            yield peer, result

    async def signatures(self, ctx, entries):
        if self.address not in ctx.permits:
            raise ValueError("no permit at seed")
        payloads, result = {}, {}
        for payload, signature in entries:
            if not verify(self.address, encode(payload), signature, ctx.signature_scheme):
                raise ValueError("invalid local signature")
            ref = digest(payload)
            payloads[ref] = self.store.bind(["approved", self.address, ref], payload)
            result[ref] = {self.address: signature}
        if payloads:
            async for peer, signatures in self.responses(
                ctx.permits, "/v1/signatures", list(payloads)
            ):
                if not isinstance(signatures, dict):
                    continue
                for ref, payload in payloads.items():
                    sig = signatures.get(ref)
                    if verify(peer, encode(payload), sig, ctx.signature_scheme):
                        result[ref][peer] = sig
        return result

    async def collect(self, ctx, payload, signature):
        result = await self.signatures(ctx, [(payload, signature)])
        return result[digest(payload)]

    async def recover_batches(self, ctx, events, rid):
        for event in eligible_batches(ctx, events, rid):
            header = event.data["header"]
            ref = digest(header)
            if not header[5] or self.store.choice(["batch", ref]) is not None:
                continue
            async for _, packet in self.responses(event.data["signatures"], "/v1/batch/" + ref):
                if not isinstance(packet, dict) or packet.get("header") != header:
                    continue
                try:
                    recovered = prepare_batch(ctx, events, self.store, packet["reveals"], header[4])
                except (KeyError, ValueError, TypeError):
                    continue
                if recovered == header:
                    self.store.bind(["served-receipt", ref], header)
                    break
            else:
                raise Pending(f"receipt batch unavailable {ref}")

    async def recover_source(self, ctx, ref):
        async for _, rows in self.responses(ctx.permits, "/v1/source/" + ref):
            if isinstance(rows, list) and digest(rows) == ref:
                self.archive.put(encode(rows))
                return
        raise Pending(f"certified market revision unavailable {ref}")
