"""Evaluate local manual field annotations without printing personal OCR content."""
import argparse
import json
import pathlib
import unicodedata


def normalize(value):
    return ''.join(unicodedata.normalize('NFKC', value).split())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--data', required=True, type=pathlib.Path)
    args = parser.parse_args()
    truth = json.loads((args.data / 'ground-truth.json').read_text(encoding='utf8'))
    results = []
    for path in sorted(args.data.glob('results-t*/result.json')):
        data = json.loads(path.read_text(encoding='utf8'))
        if not data.get('ok') or data.get('revision') != 2:
            continue
        item = {'source': str(path), 'threads': data['threads'], 'field_checks': {}, 'pages': []}
        for case in data['cases']:
            if case['name'] != 'chat_title':
                item['pages'].append({'name': case['name'], 'correct': case['page'] == case['expected_page']})
            if case['name'] not in truth:
                continue
            used = set()
            for field in truth[case['name']]:
                for i, line in enumerate(case['ocr_result']['lines']):
                    center_y = (line['bounds'][1] + line['bounds'][3]) / 2
                    if i not in used and field['y'][0] <= center_y <= field['y'][1] and normalize(field['text']) == normalize(line['text']):
                        used.add(i)
                        break
            item['field_checks'][case['name']] = {'matched': len(used), 'annotated_fields': len(truth[case['name']]),
                                                'predicted_lines': case['ocr_result']['line_count']}
        results.append(item)
    report = {'note': 'Small screenshot set with manually annotated complete fields. Truncated previews can be excluded. Repeated frames are timing trials, not additional accuracy samples.', 'runs': results}
    (args.data / 'evaluation.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf8')
    print(json.dumps(report, ensure_ascii=True, indent=2))


if __name__ == '__main__':
    main()
