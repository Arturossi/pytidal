pytidal
=======

Pattern live coding in Python, in the spirit of TidalCycles and Strudel: write music as functions of time, change
it while it plays, and render it to audio, MIDI and pictures.

.. code-block:: python

   from pytidal import *

   d1(s("bd*2 [~ sn]").bank("RolandTR909"))
   d2(note("c3 e3 g3 b3").s("sawtooth").lpf(sine.range(400, 2000).slow(4)))

Start with the :doc:`guide <user_guide>`, then use the :doc:`API reference <api/index>` when you need the exact
signature, units and defaults of something.

.. toctree::
   :maxdepth: 2
   :caption: Contents

   readme
   user_guide
   api/index
   roadmap
