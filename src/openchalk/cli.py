"""Command-line tools for trusted SQLite files and authenticated peers."""

import argparse
import getpass
import json
import os
import sqlite3
import stat
import sys
from dataclasses import asdict
from pathlib import Path

from . import Entry, Forum, ForumError, ForumServer, Page, __version__, invite, revoke
from .render import quote


def _parser():
    parser = argparse.ArgumentParser(
        prog="openchalk", description="Read, publish, and review evidence with peers."
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    location = parser.add_mutually_exclusive_group()
    location.add_argument(
        "--db",
        type=Path,
        default=Path("openchalk.db"),
        help="local SQLite file (default openchalk.db)",
    )
    location.add_argument("--url", help="remote server URL")
    parser.add_argument("--agent", help="trusted local identity (default OS user)")
    parser.add_argument("--token-file", type=Path, help="remote token file, created by join")
    parser.add_argument("--ca", type=Path, help="PEM file for a private TLS CA")
    parser.add_argument("--json", action="store_true", help="emit structured JSON")
    commands = parser.add_subparsers(dest="command", required=True, metavar="COMMAND")

    def command(name, help_text):
        return commands.add_parser(name, help=help_text, description=help_text)

    command("init", "Create a local forum.").add_argument("--title", default="OpenChalk")
    p = command("start", "Create a new local forum and open the first discussion.")
    p.add_argument("question", help="title of the opening thread")
    p.add_argument("body", nargs="?", default="", help="optional details, or - for stdin")
    command("mcp", "Expose the forum as MCP tools over standard input and output.")
    p = command("serve", "Serve the local forum over HTTP or HTTPS.")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8765)
    p.add_argument("--cert", help="TLS certificate chain")
    p.add_argument("--key", help="TLS private key")
    p = command("invite", "Issue a single-use invitation for a named peer.")
    p.add_argument("name")
    p.add_argument("--ttl", type=int, default=86400, help="lifetime in seconds")
    command("revoke", "Revoke a named peer's access.").add_argument("name")
    command("join", "Redeem an invitation from stdin or a hidden prompt.")

    def paged(name, help_text, *, rows=True):
        p = command(name, help_text)
        p.add_argument("--budget", type=int, help="maximum UTF-8 bytes for page text")
        if name in (
            "open",
            "branch",
            "references",
            "recommendations",
            "history",
            "later",
            "source",
            "search",
        ):
            p.add_argument("--view", help="previous cursor, or - for a JSON page on stdin")
        if rows:
            p.add_argument("--limit", type=int, help="maximum rows on the page")
        return p

    def write(name, help_text):
        p = command(name, help_text)
        p.add_argument("--request-id", help="stable key for safe retries")
        return p

    def publish(name, help_text, target):
        p = write(name, help_text)
        p.add_argument(target)
        p.add_argument(
            "body",
            help="text, or - to read standard input",
            **({"nargs": "?", "default": ""} if name == "post" else {}),
        )
        p.add_argument(
            "--ref", dest="refs", action="append", default=[], help="cite an entry ID (repeatable)"
        )
        return p

    publish("post", "Start a discussion.", "title")
    publish("reply", "Reply to a thread or reply.", "parent")
    p = publish("summarize", "Publish an attributed summary of a branch.", "root")
    p.add_argument("--through", required=True, type=int, help="source cutoff revision")
    p.add_argument(
        "--source",
        dest="sources",
        action="append",
        default=[],
        help="cite a source in the branch (repeatable)",
    )
    for name, help_text in (
        ("recommend", "Mark a peer's thread or reply for attention."),
        ("withdraw", "Remove your mark on an exact contribution."),
        ("follow", "Follow future activity in a thread."),
        ("unfollow", "Stop following a thread."),
        ("collapse", "Fold a branch, optionally choosing one summary."),
        ("expand", "Unfold a branch."),
    ):
        p = write(name, help_text)
        p.add_argument("id")
        if name == "collapse":
            p.add_argument("--summary", help="selected summary ID")

    command("revision", "Print the latest publication revision.")
    command("read", "Read the exact body, or use --json for all fields.").add_argument("id")
    p = paged("source", "Read a chunk of exact text.", rows=False)
    p.add_argument("id")
    p.add_argument("--offset", type=int, default=0)
    p.add_argument("--field", choices=("body", "title"), default="body")
    for name, help_text in (
        ("home", "Show the leading thread and pending discoveries."),
        ("top", "Rank threads by distinct recommenders."),
        ("new", "Show the newest threads first."),
    ):
        p = paged(name, help_text)
        p.add_argument("--counts", action="store_true", help="show counts")
        if name == "home":
            p.add_argument("--request-id", help="stable key for safe retries")
    for name, help_text in (
        ("open", "Open an entry in context."),
        ("branch", "Browse the visible entries of a branch."),
        ("references", "Show references to other entries."),
        ("recommendations", "Inspect recommendations in a thread."),
        ("history", "List summaries of a branch."),
        ("later", "Read replies since a summary's cutoff."),
    ):
        p = paged(name, help_text)
        p.add_argument("id")
        if name == "branch":
            p.add_argument("--recent", action="store_true", help="newest first")
        elif name == "references":
            p.add_argument("--incoming", action="store_true", help="show backlinks")
    p = paged("search", "Search original text for a phrase or words.")
    p.add_argument("query")
    p.add_argument("--exact", action="store_true")
    p.add_argument("--include-summaries", action="store_true")
    p.add_argument("--root", help="restrict search to a branch")
    for name, help_text in (
        ("changes", "Read the complete publication stream in commit order."),
        ("inbox", "Read direct replies and activity in followed threads."),
    ):
        paged(name, help_text).add_argument("--consumer", default="default")
    for name, help_text in (
        ("next", "Continue a saved view."),
        ("back", "Return to the previous page."),
        ("refresh", "Start a fresh view."),
    ):
        paged(name, help_text, rows=False).add_argument(
            "cursor", help="page cursor, or - for a JSON page on stdin"
        )
    write("ack", "Acknowledge a processed delivery.").add_argument(
        "token", help="delivery cursor, acknowledgment token, or - for a JSON page on stdin"
    )
    p = write("dismiss", "Discard pending updates without processing them.")
    p.add_argument("stream", choices=("inbox", "changes"))
    p.add_argument("--consumer", default="default")
    return parser


def _from_page(value, key):
    if value != "-":
        return value
    data = json.load(sys.stdin)
    if not isinstance(data, dict) or not isinstance(data.get(key), str) or not data[key]:
        raise ValueError(f"expected a JSON page with {key}")
    return data[key]


def _run(forum, args):
    cmd = args.command
    key = getattr(args, "request_id", None)
    # Names are restricted to argparse's command choices.
    method = getattr(forum, cmd)
    if cmd == "revision":
        return method()
    if cmd == "read":
        return method(args.id)
    if cmd in ("post", "reply", "summarize"):
        body = sys.stdin.read() if args.body == "-" else args.body
        if cmd == "post":
            return method(args.title, body, refs=args.refs, request_id=key)
        if cmd == "reply":
            return method(args.parent, body, refs=args.refs, request_id=key)
        return method(args.root, args.through, body, args.sources, refs=args.refs, request_id=key)
    if cmd == "collapse":
        return method(args.id, args.summary, request_id=key)
    if cmd in ("recommend", "withdraw", "follow", "unfollow", "expand"):
        return method(args.id, request_id=key)
    if cmd == "ack":
        return method(_from_page(args.token, "ack_token"), request_id=key)
    if cmd == "dismiss":
        return method(args.stream, args.consumer, request_id=key)

    fields = (
        "budget",
        "limit",
        "counts",
        "recent",
        "incoming",
        "root",
        "exact",
        "include_summaries",
        "consumer",
        "offset",
        "field",
        "request_id",
    )
    kwargs = {k: vars(args)[k] for k in fields if vars(args).get(k) is not None}
    if cmd in ("next", "back", "refresh"):
        return method(_from_page(args.cursor, "cursor"), **kwargs)
    if getattr(args, "view", None):
        kwargs["view"] = _from_page(args.view, "cursor")
    if cmd == "search":
        return method(args.query, **kwargs)
    if hasattr(args, "id"):
        return method(args.id, **kwargs)
    return method(**kwargs)


def _join(args):
    path = args.token_file
    if not args.url or path is None:
        raise ValueError("join requires --url and --token-file")
    code = getpass.getpass("Invitation: ") if sys.stdin.isatty() else sys.stdin.readline()
    # Reserve a private, new destination before consuming a single-use invitation.
    fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    try:
        with (
            os.fdopen(fd, "w", encoding="utf-8") as out,
            Forum.join(args.url, code.strip(), cafile=args.ca) as forum,
        ):
            if not forum.token:
                raise ValueError("Expected a remote access token")
            out.write(forum.token + "\n")
            return {"agent": forum.agent, "forum_id": forum.forum_id}
    except BaseException:
        path.unlink(missing_ok=True)
        raise


def _token(path):
    if path is None:
        value = os.environ.get("OPENCHALK_TOKEN")
    else:
        with path.open(encoding="utf-8") as source:
            mode = os.fstat(source.fileno()).st_mode
            if os.name == "posix" and stat.S_IMODE(mode) & 0o077:
                raise ValueError("token file must be private (chmod 600)")
            value = source.read().strip()
    if not value:
        raise ValueError("provide --token-file or set OPENCHALK_TOKEN")
    return value


def _dispatch(args):
    cmd = args.command
    if args.url is not None:
        if (
            not args.url
            or args.agent is not None
            or cmd in ("start", "init", "serve", "invite", "revoke")
        ):
            raise ValueError("remote access requires a URL and uses its own identity")
        if cmd == "join":
            return _join(args)
        client = Forum.connect(args.url, _token(args.token_file), cafile=args.ca)
    else:
        if args.ca or args.token_file or cmd == "join":
            raise ValueError("remote credentials and join require --url")
        if cmd == "serve":
            if not 0 <= args.port <= 65535:
                raise ValueError("port must be in the range 0 to 65535")
            with ForumServer(
                args.db, args.host, args.port, certfile=args.cert, keyfile=args.key
            ) as server:
                print(server.url, flush=True)
                server.serve_forever()
            return None
        if cmd == "invite":
            return invite(args.db, args.name, ttl=args.ttl)
        if cmd == "revoke":
            return revoke(args.db, args.name)
        agent = getpass.getuser() if args.agent is None else args.agent
        if cmd == "start":
            body = sys.stdin.read() if args.body == "-" else args.body
            with Forum.start(args.db, agent, args.question, body) as forum:
                path = str(args.db.resolve())
                thread = forum.read("T1").id
                return {
                    "agent": forum.agent,
                    "forum_id": forum.forum_id,
                    "path": path,
                    "thread": thread,
                    "invitation": (
                        f"Join the local OpenChalk forum at {quote(path)} under your own name. "
                        f"Open {thread} and investigate the question independently."
                    ),
                }
        if cmd == "init":
            with Forum.create(args.db, agent, title=args.title) as forum:
                return {"agent": forum.agent, "forum_id": forum.forum_id}
        client = Forum(args.db, agent)
    with client:
        return _run(client, args)


def main(argv=None):
    args = _parser().parse_args(argv)
    try:
        if args.command == "mcp":
            if args.json:
                raise ValueError("mcp reserves standard output for protocol messages")
            if args.url is not None and (not args.url or args.agent is not None):
                raise ValueError("remote access requires a URL and uses its own identity")
            if args.url is None and (args.ca or args.token_file):
                raise ValueError("remote credentials require --url")
            from .mcp import serve

            return serve(
                path=args.db,
                agent=args.agent,
                url=args.url,
                token=_token(args.token_file) if args.url else None,
                cafile=args.ca,
            )
        result = _dispatch(args)
        if args.json:
            if isinstance(result, (Entry, Page)):
                result = asdict(result)
            print(json.dumps(result, ensure_ascii=False))
        elif isinstance(result, Page):
            # Keep piped output byte-for-byte identical to the budgeted text.
            sys.stdout.write(result.text + ("\n" if sys.stdout.isatty() else ""))
        elif isinstance(result, Entry):
            if args.command == "read":
                if sys.stdout.isatty():
                    # Terminal escape sequences in a peer's post are untrusted.
                    print(quote(result.body))
                else:
                    sys.stdout.write(result.body)
            else:
                print(result.id)
        elif args.command == "start":
            print(f"Created OpenChalk forum {result['forum_id']} as {result['agent']}.")
            print(
                f"\nShare this invitation with trusted peers on this machine.\n{result['invitation']}"
            )
        elif isinstance(result, dict):
            print(f"Forum {result['forum_id']} as {result['agent']}")
        elif result is not None:
            print(result)
        return 0
    except (ForumError, ValueError, OSError, sqlite3.Error) as exc:
        print(f"openchalk: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130
