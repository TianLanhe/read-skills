#!/usr/bin/env python3
"""Render a checked book summary as Markdown ready for a chat response."""

from html import unescape
import re

from render_summary import (
    BOOK_LABELS, CHAPTER_LABELS, DEPTHS, LABELS, PARTIAL_LABELS, format_inline,
    read_blocks, read_report, read_sources, read_summary, run_export,
)


def literal(text):
    safe = re.sub(r'([\\[\]<>&*_\x60#|!~=+\-])', r'\\\1', text)
    return re.sub(r'^(\s*\d+)([.)])(?=\s)', r'\1\\\2', safe, flags=re.MULTILINE)


def single_line(text):
    # HTML and EPUB collapse line breaks inside a paragraph. In Markdown
    # those breaks can instead start a heading, a list, or a new paragraph.
    return ' '.join(text.splitlines()).strip()


def passage_parts(data, identifier, lang_key, level):
    overview, blocks, sources = read_summary(data, identifier)

    def inline(text):
        markup = format_inline(text.strip(), identifier, len(sources), literal,
                               lambda value: f'<strong>{value}</strong>', lambda n: f'[{n}]')
        return single_line(markup)

    yield inline(overview)
    for kind, value, option in read_blocks(blocks, identifier):
        if kind == 'heading':
            yield f'{"#" * (level + option)} {literal(single_line(value))}'
        elif kind == 'paragraph':
            yield inline(value)
        else:
            rows = []
            for number, item in enumerate(value, 1):
                marker = f'{number}. ' if option else '- '
                rows.append(marker + inline(item))
            yield '\n'.join(rows)

    if sources:
        yield f'{"#" * (level + 1)} {LABELS[lang_key][5]}'
        for number, location, reason, excerpt in read_sources(sources, identifier):
            yield f'**[{number}] {literal(single_line(location))}**\n\n{literal(single_line(reason))}'
            if excerpt:
                yield '\n'.join(f'> {literal(line)}' for line in excerpt.split('\n'))


def entry_label(entry, language):
    _, _, _, partial, missing, generated, *_ = CHAPTER_LABELS[language]
    labels = [unescape(entry['title'])]
    if entry['generated']:
        labels.append(generated)
    if entry['status'] != 'complete':
        labels.append(missing if entry['status'] == 'missing' else partial)
    return literal(single_line(' · '.join(labels)))


def layered_parts(report, mode):
    language = report['lang_key']
    chapter_label, section_label, directory, *_ = CHAPTER_LABELS[language]
    yield f'## {chapter_label if mode == "chapters" else section_label}'
    yield f'**{directory}**'
    toc = []
    last_part = ''
    for chapter in report['chapters']:
        part = chapter['part']
        if part and part != last_part:
            toc.append(f'- **{literal(single_line(unescape(part)))}**')
        indent = '  ' if part else ''
        toc.append(f'{indent}- {entry_label(chapter, language)}')
        if mode == 'sections':
            toc.extend(f'{indent}  - {entry_label(section, language)}' for section in chapter['sections'])
        last_part = part
    yield '\n'.join(toc)
    for chapter in report['chapters']:
        if chapter['status'] == 'missing':
            continue
        number = chapter['number']
        yield f'### {entry_label(chapter, language)}'
        if chapter['scope']:
            yield f'{LABELS[language][0]} · {literal(single_line(unescape(chapter["scope"])))}'
        if mode == 'chapters':
            yield from passage_parts(chapter['summary'], f'chapters-{number}', language, 3)
        else:
            for section in chapter['sections']:
                if section['status'] == 'missing':
                    continue
                yield f'#### {entry_label(section, language)}'
                if section['scope']:
                    yield f'{LABELS[language][0]} · {literal(single_line(unescape(section["scope"])))}'
                yield from passage_parts(section['summary'], f'sections-{number}-{section["number"]}', language, 4)


def render_markdown(data):
    report = read_report(data)
    language = report['lang_key']
    coverage, gap_label, spoiler_label, *_ = LABELS[language]
    parts = [f'# {literal(single_line(report["title"]))}', f'{coverage} · {literal(single_line(report["scope"]))}']
    if report['gaps']:
        parts.append(f'**{gap_label}**\n\n' + '\n'.join(f'- {literal(single_line(gap))}' for gap in report['gaps']))
    if report['spoiler']:
        parts.append(spoiler_label)
    for mode, labels in DEPTHS.items():
        if mode not in report['summaries']:
            continue
        label = labels[0 if language == 'zh' else 1]
        if report['views']:
            overview_label = BOOK_LABELS if report['full_coverage'] else PARTIAL_LABELS
            label = f'{overview_label[language]} {label}'
        parts.append(f'## {label}')
        parts.extend(passage_parts(report['summaries'][mode], mode, language, 2))
    for mode in ('chapters', 'sections'):
        if mode in report['views']:
            parts.extend(layered_parts(report, mode))
    return '\n\n'.join(parts) + '\n'


if __name__ == '__main__':
    run_export('md', render_markdown, __doc__)
