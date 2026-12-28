"""Ikigai: capítulos del markup actual (li.min-w-0 + h3, sin img[alt])."""

from core.disk_cache import search_cache
from sources.ikigai import IkigaiSource

PAGE_1 = """
<section class="flex flex-col">
  <a href="/capitulo/111/">Empezar a leer</a>
  <div class="grid grid-cols-2">
    <a href="/capitulo/111/">Primer cap.</a>
    <a href="/capitulo/222/">Último cap.</a>
  </div>
</section>
<div class="min-w-0 flex-1"><section class="w-full"><ul class="grid gap-2 lg:grid-cols-2">
  <li class="min-w-0"><a href="/capitulo/111/"><div><h3>Capítulo 1</h3><span><span>4</span><span>107</span><time>hace 1 h</time></span></div><span>NUEVO</span></a></li>
  <li class="min-w-0"><a href="/capitulo/222/"><div><h3>Capítulo 2.5</h3><span><span>0</span><span>0</span><time>hace 2 h</time></span></div></a></li>
</ul></section></div>
<a href="https://visualikigai.cmpunjabrashancard.pk/series/demo/?ordenar=asc&pagina=2">2</a>
"""

PAGE_2 = """
<section class="w-full"><ul class="grid gap-2 lg:grid-cols-2">
  <li class="min-w-0"><a href="/capitulo/333/"><div><h3>Capítulo 3</h3></div></a></li>
</ul></section>
"""


def test_chapters_ignore_nav_links_and_read_h3_numbers(monkeypatch):
    src = IkigaiSource()
    content_id = 'zz-test-ikigai-chapters'
    search_cache.delete(f'ikigai:chapters:{content_id}')
    pages = {'&pagina=2': PAGE_2, '?ordenar=asc': PAGE_1}
    monkeypatch.setattr(src, '_fetch_url', lambda url: next(v for k, v in pages.items() if k in url))

    chapters = src.get_chapters_sync(content_id)

    assert [(c.number, c.id) for c in chapters] == [('1', '111'), ('2.5', '222'), ('3', '333')]
    search_cache.delete(f'ikigai:chapters:{content_id}')
