"""Programming languages, and what a line of code can look like in each of them.

A form is a line with places for words, in the order in which they are sung:
{f} the name of a function, {v} of something else, {C} of a class, {s} a text in quotes, {t} the words as they are.
A form can have a word before a colon-less arrow: "if -> if ({f}({s})) {" is only for words that start with "if", and that
word is then the one in the code. Forms that open a block name the line that closes it after "...".
"""

import re
from dataclasses import dataclass, field
from functools import cached_property

PLACE = re.compile(r"\{([fvCst])\}")


@dataclass(frozen=True)
class Form:
    first: str  # the sung word that it needs, or nothing
    code: str
    close: str | None = None  # it opens a block, and this ends it. Empty: only less indented

    @cached_property
    def places(self) -> list[str]:
        return PLACE.findall(self.code)

    @property
    def least(self) -> int:
        """How many words it needs."""
        return len(self.places) + bool(self.first)


def _forms(text: str) -> tuple[Form, ...]:
    found = []
    for row in filter(None, map(str.strip, text.strip().splitlines())):
        first, arrow, code = row.partition(" -> ")
        first, code = (first, code) if arrow else ("", row)
        code, dots, close = code.partition(" ... ") if " ... " in code else (code.removesuffix(" ..."), code.endswith(" ..."), "")
        found.append(Form(first, code, close if dots else None))
    return tuple(found)


@dataclass(frozen=True)
class Language:
    id: str
    name: str
    ending: str  # of its files
    case: str  # camel, snake, pascal or kebab
    comment: tuple[str, str]  # before and after
    words: frozenset[str]  # that mean something in the language
    forms: tuple[Form, ...]
    fill: tuple[str, ...]  # before the first word and where nobody sings: {title}, {maker}
    quote: str = '"'
    tab: int = 2
    word_case: bool = True  # small letters and capitals are not the same
    path: tuple[str, ...] = ("src",)
    extra: dict = field(default_factory=dict, hash=False)


def _language(id: str, name: str, ending: str, case: str, comment: str, words: str, forms: str, fill: str, **more) -> Language:
    before, _, after = comment.partition("…")
    return Language(id, name, ending, case, (before, after), frozenset(words.split()), _forms(forms), tuple(filter(None, map(str.strip, fill.strip().splitlines()))), **more)


LANGUAGES = {l.id: l for l in (
    _language("typescript", "TypeScript", ".ts", "camel", "// ", "const let var function return if else while for of in new await async import from export throw try catch class this true false null undefined typeof break continue switch case default void", """
        {f}({s});
        {v}.{f}({s});
        {v}.{f}({s});
        {v}.{f}({v});
        {f}({v}, {s});
        const {v} = {s};
        const {v} = {f}({s});
        let {v} = {f}({v});
        await {f}({s});
        await {v}.{f}({s});
        return {f}({s});
        {v}.{v} = {s};
        {v} ??= {s};
        {v} && {f}({s});
        {v}?.{f}({s});
        console.log({s});
        throw new {C}({s});
        import { {v} } from {s};
        new {C}({s});
        function {f}({v}) { ... }
        const {v} = async () => { ... };
        {f}({v}, () => { ... });
        {f}({s}, ({v}) => { ... });
        while ({f}({s})) { ... }
        if ({f}({s})) { ... }
        if -> if ({f}({s})) { ... }
        if -> if ({v}.{f}({s})) { ... }
        if -> if ({v}) { ... }
        while -> while ({f}({s})) { ... }
        while -> while ({v}) { ... }
        for -> for (const {v} of {v}) { ... }
        this -> this.{f}({s});
        this -> this.{v} = {s};
        new -> new {C}({s});
        return -> return {f}({s});
        try -> try { {f}({s}) } catch {}
        let -> let {v} = {s};
        break -> break {v};
    """, """
        import { play } from "./song";
        await play("{title}");
        // {title}
        const by = "{maker}";
        song.volume = 100;
    """),
    _language("python", "Python", ".py", "snake", "# ", "def return if elif else while for in not and or is import from as with class try except raise pass break continue True False None lambda yield async await assert del global self", """
        {f}({s})
        {v}.{f}({s})
        {v}.{f}({s})
        {v} = {s}
        {v} = {f}({s})
        {v}, {v} = {f}({s})
        {v} += {s}
        return {f}({s})
        print({s})
        await {f}({s})
        assert {v}, {s}
        raise {C}({s})
        from {v} import {v}
        yield {f}({s})
        {v}[{s}] = True
        def {f}({v}): ...
        async def {f}({v}): ...
        while {v}.{f}({s}): ...
        with {f}({s}): ...
        class {C}({C}): ...
        if -> if {v}.{f}({s}): ...
        if -> if {f}({s}): ...
        if -> if {v}: ...
        while -> while {f}({s}): ...
        while -> while {v}: ...
        for -> for {v} in {v}: ...
        with -> with {f}({s}): ...
        not -> not {f}({s})
        try -> try: {f}({s})
        return -> return {f}({s})
        from -> from {v} import {v}
        is -> is_{v} = {s}
    """, """
        from song import play
        play("{title}")
        # {title}
        __author__ = "{maker}"
        volume = 100
    """, tab=4, path=("app",)),
    _language("rust", "Rust", ".rs", "snake", "// ", "fn let mut pub struct impl enum match if else while for in loop return use mod self Self true false async await move ref static const where break continue dyn trait", """
        {f}({s});
        {v}.{f}({s})?;
        {v}.{f}({s});
        let {v} = {s};
        let {v} = {f}({s});
        let mut {v} = {f}({v});
        println!({s});
        {C}::{f}({s});
        {v}.{f}().await?;
        return {f}({s});
        panic!({s});
        assert!({v}, {s});
        {v}.expect({s});
        fn {f}({v}: &str) { ... }
        pub fn {f}({v}: Heart) { ... }
        while let Some({v}) = {f}({s}) { ... }
        impl {C} for {C} { ... }
        match {f}({s}) { ... }
        if -> if {f}({s}) { ... }
        if -> if let Some({v}) = {f}({s}) { ... }
        if -> if {v} { ... }
        while -> while {f}({s}) { ... }
        for -> for {v} in {v} { ... }
        let -> let {v} = {s};
        move -> move || {f}({s});
        return -> return {f}({s});
    """, """
        use song::play;
        play("{title}");
        // {title}
        let by = "{maker}";
        let volume = 100;
    """, tab=4),
    _language("go", "Go", ".go", "camel", "// ", "func var const return if else for range go defer chan select case switch package import type struct interface map true false nil break continue", """
        {f}({s})
        {v}.{f}({s})
        {v} := {s}
        {v} := {f}({s})
        {v}, err := {f}({s})
        fmt.Println({s})
        go {f}({s})
        defer {f}({s})
        {v} <- {s}
        return {f}({s})
        panic({s})
        var {v} = {s}
        func {f}({v} string) { ... }
        for {v}.{f}({s}) { ... }
        go func({v} Heart) { ... }()
        if {v} := {f}({s}); {v} { ... }
        if -> if {f}({s}) { ... }
        if -> if {v} { ... }
        for -> for _, {v} := range {v} { ... }
        go -> go {f}({s})
        return -> return {f}({s})
    """, """
        package main
        play("{title}")
        // {title}
        by := "{maker}"
        volume := 100
    """, tab=4, path=("cmd",)),
    _language("csharp", "C#", ".cs", "pascal", "// ", "using namespace public private static void class new return if else while for foreach in var string int bool true false null await async throw try catch this base override break continue", """
        {f}({s});
        {v}.{f}({s});
        {v}.{f}({s});
        var {v} = {s};
        var {v} = {f}({s});
        string {v} = {s};
        await {f}({s});
        await {v}.{f}({s});
        Console.WriteLine({s});
        throw new {C}({s});
        return {f}({s});
        {v}?.{f}({s});
        {v} ??= {s};
        public void {f}({C} {v}) { ... }
        async Task {f}({C} {v}) { ... }
        foreach (var {v} in {v}) { ... }
        while ({f}({s})) { ... }
        if -> if ({f}({s})) { ... }
        if -> if ({v}) { ... }
        while -> while ({f}({s})) { ... }
        for -> foreach (var {v} in {v}) { ... }
        this -> this.{f}({s});
        new -> new {C}({s});
        return -> return {f}({s});
    """, """
        using Song;
        Play("{title}");
        // {title}
        var by = "{maker}";
        Volume = 100;
    """, tab=4, path=("Songs",)),
    _language("cpp", "C++", ".cpp", "snake", "// ", "auto void int bool char const return if else while for class struct public private new delete this throw try catch namespace using template true false nullptr break continue std", """
        {f}({s});
        {v}->{f}({s});
        {v}.{f}({s});
        auto {v} = {f}({s});
        std::string {v} = {s};
        std::cout << {s};
        {C}::{f}({s});
        return {f}({s});
        throw {C}({s});
        {v} << {f}({s});
        delete {v};
        void {f}({C}& {v}) { ... }
        for (auto& {v} : {v}) { ... }
        while ({v}->{f}({s})) { ... }
        if -> if ({f}({s})) { ... }
        if -> if (!{v}) { ... }
        while -> while ({v}) { ... }
        for -> for (auto& {v} : {v}) { ... }
        this -> this->{f}({s});
        new -> new {C}({s});
        return -> return {f}({s});
    """, """
        #include <song>
        play("{title}");
        // {title}
        auto by = "{maker}";
        volume = 100;
    """, tab=4),
    _language("sql", "SQL", ".sql", "snake", "-- ", "SELECT FROM WHERE AND OR NOT NULL INSERT INTO VALUES UPDATE SET DELETE JOIN ON AS IN LIKE IS ORDER BY LIMIT CREATE TABLE DROP EXISTS UNION ALL DISTINCT CASE WHEN THEN ELSE END RETURN", """
        SELECT {v} FROM {v};
        SELECT {s} FROM {v};
        INSERT INTO {v} VALUES ({s});
        UPDATE {v} SET {v} = {s};
        DELETE FROM {v} WHERE {v} = {s};
        CALL {f}({s});
        DROP TABLE {v};
        CREATE TABLE {v} ({v} TEXT);
        SELECT {f}({s}) AS {v};
        SET {v} = {s};
        SELECT * FROM {v} ...
        WHERE {v} = {s}
        WHERE {v} LIKE {s};
        AND {v} = {s}
        OR {f}({s})
        JOIN {v} ON {v} = {s}
        and -> AND {v} = {s}
        and -> AND {v}
        or -> OR {v} = {s}
        where -> WHERE {v} = {s}
        when -> WHEN {v} THEN {s}
        from -> FROM {v} JOIN {v}
        all -> UNION ALL {f}({s})
        not -> NOT {f}({s})
    """, """
        USE song;
        SELECT * FROM music;
        -- {title}
        -- {maker}
        COMMIT;
    """, quote="'", word_case=False, path=("db",)),
    _language("html", "HTML", ".html", "kebab", "<!-- … -->", "html head body div span p h1 h2 h3 a img button section main title script style class id href src em strong br li ul", """
        <h1>{t}</h1>
        <h2>{t}</h2>
        <p>{t}</p>
        <em>{t}</em>
        <strong>{t}</strong>
        <button id={s}>{t}</button>
        <a href={s}>{t}</a>
        <p class={s}>{t}</p>
        <{v} {v}={s} />
        <img alt={s} />
        <{v}>{t}</{v2}>
        <div class={s}> ... </div>
        <section id={s}> ... </section>
        <main {v}={s}> ... </main>
        <ul title={s}> ... </ul>
    """, """
        <title>{title}</title>
        <!-- {title} -->
        <meta name="by" content="{maker}">
        <audio autoplay>
    """, path=("public",)),
    _language("css", "CSS", ".css", "kebab", "/* … */", "color background opacity transform animation display position content filter transition important media keyframes hover root var", """
        {v}: {t};
        {v}: {s};
        --{v}: {s};
        {v}: {f}({t});
        content: {s};
        animation: {v} {f}(1s);
        filter: {f}({t});
        transition: {v} {f}(1s);
        .{v} { ... }
        #{v}:hover { ... }
        .{v} > .{v} { ... }
        @media ({v}: {t}) { ... }
        @keyframes {v} { ... }
        :root .{v} { ... }
        not -> :not(.{v}) { ... }
    """, """
        @import "song.css";
        /* {title} */
        /* {maker} */
        opacity: 1;
    """, path=("styles",)),
    _language("json", "JSON", ".json", "camel", "// ", "true false null", """
        {s}: {s},
        {s}: {s},
        {s}: true,
        {s}: false,
        {s}: null,
        {s}: [{s}, {s}],
        {s}: { ... },
        {s}: [ ... ],
    """, """
        "song": "{title}",
        "by": "{maker}",
        "volume": 100,
        "loop": true,
    """, path=("data",)),
    _language("terminal", "Terminal", ".sh", "kebab", "# ", "git echo cd sudo rm npm run mkdir export while do done if then fi for in ssh curl cat grep kill open touch commit push checkout exit sleep", """
        $ echo {s}
        $ git commit -m {s}
        $ git checkout {v}
        $ {v} --{v} {s}
        $ sudo {f} {s}
        $ npm run {v}
        $ cd ~/{v}/{v}
        $ mkdir {v}
        $ rm -rf ./{v}
        $ ./{f}.sh {s}
        $ {v} | grep {s}
        $ export {v}={s}
        $ kill -9 {v}
        $ ssh {v}@{v}
        $ open {s}
        $ while {f} {s}; do ... done
        if -> $ if {f} {s}; then ... fi
        for -> $ for {v} in {v}; do ... done
        while -> $ while {f} {s}; do ... done
        go -> $ go run {v}
        find -> $ find . -name {s}
        open -> $ open {s}
        cut -> $ cut {s}
    """, """
        $ play {title}
        # {title}
        $ whoami
        {maker}
        $ clear
    """, path=("~",)),
    _language("lua", "Lua", ".lua", "camel", "-- ", "local function end if then else elseif while do for in return not and or true false nil break repeat until", """
        {f}({s})
        {v}:{f}({s})
        {v}.{v} = {s}
        local {v} = {s}
        local {v} = {f}({s})
        print({s})
        return {f}({s})
        error({s})
        {v} = {v} .. {s}
        function {f}({v}) ... end
        while {f}({s}) do ... end
        {v}:connect(function({v}) ... end)
        if -> if {f}({s}) then ... end
        if -> if {v} then ... end
        while -> while {v} do ... end
        for -> for _, {v} in pairs({v}) do ... end
        not -> not {f}({s})
        until -> until {f}({s})
        return -> return {f}({s})
    """, """
        require("song")
        play("{title}")
        -- {title}
        local by = "{maker}"
        volume = 100
    """, path=("scripts",)),
)}  # fmt: skip
