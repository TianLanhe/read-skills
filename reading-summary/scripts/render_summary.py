#!/usr/bin/env python3
"""Render a checked book summary as a self-contained reading page."""

import argparse
from html import escape
import json
from pathlib import Path
import re
from string import Template


TEMPLATE = Path(__file__).resolve().parents[1] / 'assets' / 'summary.html'
DEPTHS = {
    '30s': ('30 秒', '30 seconds'),
    '3m': ('3 分钟', '3 minutes'),
    '10m': ('10 分钟', '10 minutes'),
}
LABELS = {
    'zh': ('实际覆盖', '缺少原文', '包含剧透', '阅读档位', '本档目录', '回看原文', '原文索引'),
    'en': ('Coverage', 'Source gaps', 'Contains spoilers', 'Reading length', 'Contents', 'Passages', 'Source note'),
}
INLINE = re.compile(r'\*\*(.+?)\*\*|\\(\[[1-9][0-9]*\])|\[([1-9][0-9]*)\]')


def as_object(value, context):
    if not isinstance(value, dict):
        raise ValueError(f'{context} must be an object')
    return value


def as_list(value, context):
    if not isinstance(value, list):
        raise ValueError(f'{context} must be a list')
    return value


def as_text(value, context):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f'{context} must be non-empty text')
    return value


def inline(text, mode, source_count, source_label):
    rendered = []
    start = 0
    for token in INLINE.finditer(text):
        rendered.append(escape(text[start:token.start()]))
        bold, literal, reference = token.groups()
        if bold is not None:
            rendered.append(f'<strong>{inline(bold, mode, source_count, source_label)}</strong>')
        elif literal is not None:
            rendered.append(literal)
        else:
            number = int(reference)
            if number > source_count:
                raise ValueError(f'{mode}: [{number}] has no corresponding source')
            rendered.append(
                f'<a class="source-ref" href="#source-{mode}-{number}" '
                f'aria-label="{source_label} {number}">[{number}]</a>'
            )
        start = token.end()
    rendered.append(escape(text[start:]))
    return ''.join(rendered)


def render_sources(sources, mode, label):
    if not sources:
        return ''
    entries = []
    for number, data in enumerate(sources, 1):
        source = as_object(data, f'{mode} source {number}')
        location = escape(as_text(source.get('location'), f'{mode} source {number} location'))
        reason = escape(as_text(source.get('reason'), f'{mode} source {number} reason'))
        excerpt = ''
        if 'excerpt' in source:
            excerpt = escape(as_text(source['excerpt'], f'{mode} source {number} excerpt'))
            excerpt = f'<blockquote>{excerpt}</blockquote>'
        entries.append(
            f'<details id="source-{mode}-{number}">'
            f'<summary><span class="source-number">[{number}]</span> {location}</summary>'
            f'<div class="source-body"><p>{reason}</p>{excerpt}</div></details>'
        )
    return f'<section class="sources" aria-label="{label}"><h3>{label}</h3>{"".join(entries)}</section>'


def render_blocks(blocks, mode, format_inline, contents_label):
    markup = []
    headings = []
    for entry in blocks:
        block = as_object(entry, f'{mode} block')
        kind = block.get('kind')
        if kind == 'heading':
            level = block.get('level', 1)
            if type(level) is not int or level not in (1, 2):
                raise ValueError(f'{mode}: heading level must be 1 or 2')
            if level == 2 and not headings:
                raise ValueError(f'{mode}: the first heading must have level 1')
            identifier = f'section-{mode}-{len(headings) + 1}'
            heading = escape(as_text(block.get('text'), f'{mode} heading'))
            tag = f'h{level + 2}'
            headings.append((identifier, heading, level))
            markup.append(f'<{tag} id="{identifier}">{heading}</{tag}>')
        elif kind == 'paragraph':
            paragraph = as_text(block.get('text'), f'{mode} paragraph')
            markup.append(f'<p>{format_inline(paragraph)}</p>')
        elif kind == 'list':
            items = as_list(block.get('items'), f'{mode} list items')
            ordered = block.get('ordered', False)
            if not items or not isinstance(ordered, bool):
                raise ValueError(f'{mode}: a list needs items and a boolean ordered flag')
            tag = 'ol' if ordered else 'ul'
            entries = ''.join(f'<li>{format_inline(as_text(item, f"{mode} list item"))}</li>' for item in items)
            markup.append(f'<{tag}>{entries}</{tag}>')
        else:
            raise ValueError(f'{mode}: unknown block kind {kind!r}')

    contents = ''
    if len(headings) >= 3 or (mode == '10m' and len(headings) >= 2):
        links = ''.join(
            f'<li class="toc-level-{level}"><a href="#{identifier}">{heading}</a></li>'
            for identifier, heading, level in headings
        )
        contents = f'<nav class="contents" aria-label="{contents_label}"><p>{contents_label}</p><ul>{links}</ul></nav>'
    return contents + ''.join(markup)


def render_document(data):
    report = as_object(data, 'report')
    title = escape(as_text(report.get('title'), 'title'))
    scope = escape(as_text(report.get('scope'), 'scope'))
    language = as_text(report.get('lang', 'zh-CN'), 'lang')
    chinese = language.lower().split('-')[0] == 'zh'
    coverage, gap_label, spoiler_label, depth_label, contents_label, sources_label, ref_label = LABELS['zh' if chinese else 'en']
    gaps = as_list(report.get('gaps', []), 'gaps')
    gap_markup = ''.join(f'<li>{escape(as_text(gap, "source gap"))}</li>' for gap in gaps)
    gaps_markup = f'<div class="gaps"><strong>{gap_label}</strong><ul>{gap_markup}</ul></div>' if gaps else ''
    spoiler = report.get('spoiler', False)
    if not isinstance(spoiler, bool):
        raise ValueError('spoiler must be a boolean')
    spoiler_markup = f'<p class="spoiler">{spoiler_label}</p>' if spoiler else ''

    by_mode = {}
    for entry in as_list(report.get('summaries'), 'summaries'):
        summary = as_object(entry, 'summary')
        mode = as_text(summary.get('mode'), 'mode')
        if mode not in DEPTHS or mode in by_mode:
            raise ValueError(f'unknown or duplicate mode: {mode}')
        by_mode[mode] = summary
    if not by_mode:
        raise ValueError('summaries must contain at least one depth')

    default = '3m' if '3m' in by_mode else next(mode for mode in DEPTHS if mode in by_mode)
    articles = []
    controls = []
    for mode, labels in DEPTHS.items():
        if mode not in by_mode:
            continue
        summary = by_mode[mode]
        depth = labels[0 if chinese else 1]
        sources = as_list(summary.get('sources', []), f'{mode} sources')
        def format_inline(text):
            return inline(text, mode, len(sources), ref_label)

        overview = format_inline(as_text(summary.get('overview'), f'{mode} overview'))
        blocks = render_blocks(as_list(summary.get('blocks', []), f'{mode} blocks'), mode, format_inline, contents_label)
        index = render_sources(sources, mode, sources_label)
        articles.append(
            f'<article id="summary-{mode}" data-mode="{mode}" aria-labelledby="depth-title-{mode}">'
            f'<h2 class="mode-title" id="depth-title-{mode}">{depth}</h2>'
            f'<p class="overview">{overview}</p>{blocks}{index}</article>'
        )
        checked = ' checked' if mode == default else ''
        controls.append(f'<label><input type="radio" name="depth" value="{mode}"{checked}><span>{depth}</span></label>')

    chooser = ''
    if len(controls) > 1:
        chooser = f'<fieldset class="depth" hidden><legend>{depth_label}</legend>{"".join(controls)}</fieldset>'
    return Template(TEMPLATE.read_text(encoding='utf-8')).substitute(
        language=escape(language), title=title, coverage=coverage, scope=scope, gaps=gaps_markup,
        spoiler=spoiler_markup, chooser=chooser, articles=''.join(articles),
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('summary', type=Path, help='UTF-8 JSON containing the checked summary')
    parser.add_argument('--output', type=Path, required=True, help='path to a new HTML file')
    args = parser.parse_args()
    if args.output.suffix.lower() != '.html':
        parser.error('--output must have an .html extension')

    try:
        data = json.loads(args.summary.read_text(encoding='utf-8'))
        document = render_document(data)
        with args.output.open('x', encoding='utf-8') as output:
            output.write(document)
    except FileExistsError:
        parser.exit(2, f'Output already exists: {args.output}\n')
    except (OSError, ValueError) as error:
        parser.exit(2, f'Unable to render summary: {error}\n')
    print(args.output.resolve())


if __name__ == '__main__':
    main()
