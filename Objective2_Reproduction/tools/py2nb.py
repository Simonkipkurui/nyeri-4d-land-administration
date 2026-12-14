"""Convert a percent-format script (# %% and # %% [markdown]) into a notebook."""
import sys, nbformat as nbf


def convert(src, dst):
    cells, kind, buf = [], None, []
    def flush():
        if kind is None: return
        text = '\n'.join(buf).strip('\n')
        if kind == 'md':
            text = '\n'.join(l[2:] if l.startswith('# ') else ('' if l == '#' else l) for l in text.split('\n'))
            cells.append(nbf.v4.new_markdown_cell(text))
        elif text:
            cells.append(nbf.v4.new_code_cell(text))
    for line in open(src, encoding='utf-8').read().split('\n'):
        if line.startswith('# %%'):
            flush(); buf = []
            kind = 'md' if '[markdown]' in line else 'code'
        else:
            buf.append(line)
    flush()
    nb = nbf.v4.new_notebook(); nb['cells'] = cells
    nb['metadata'] = {'kernelspec': {'name': 'python3', 'display_name': 'Python 3'}, 'language_info': {'name': 'python'}}
    nbf.write(nb, dst)


if __name__ == '__main__':
    for s in sys.argv[1:]:
        convert(s, s.replace('src/', '').replace('.py', '.ipynb'))
        print('built', s)
