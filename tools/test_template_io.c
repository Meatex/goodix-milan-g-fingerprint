/* Round-trip test for the stored-print encoding.
 *
 * This links drivers/goodixspi_match.c and calls the functions the driver
 * calls. A previous version of this test carried its own copy of the
 * encoding, passed, and left a malformed type string in the driver - "a(u@ay)"
 * is a valid GVariant format string but not a valid type string, so the
 * builder silently produced nothing and the test crashed rather than failing.
 * Testing a replica proves nothing about the original.
 *
 * Build: tools/build-tests.sh
 */

#include <glib.h>
#include <stdio.h>
#include <string.h>

#include "goodixspi_match.h"

#define NPX GOODIXSPI_MATCH_NPX

static guint failures;

static void
check (gboolean ok, const char *what)
{
  g_print ("  %-52s %s\n", what, ok ? "ok" : "FAIL");
  if (!ok)
    failures++;
}

static GArray *
make_templates (guint n)
{
  GArray *a = g_array_new (FALSE, FALSE, sizeof (GoodixSpiTemplate));

  for (guint k = 0; k < n; k++)
    {
      GoodixSpiTemplate t;

      for (guint i = 0; i < NPX; i++)
        t.px[i] = (gint8) ((i * (k + 3)) % 251 - 125);
      g_array_append_val (a, t);
    }
  return a;
}

/* Serialise, push through raw bytes exactly as storage does, and read back. */
static GVariant *
through_storage (GVariant *v)
{
  gsize sz;
  guchar *buf;

  g_variant_ref_sink (v);
  sz = g_variant_get_size (v);
  buf = g_malloc (sz);
  g_variant_store (v, buf);
  g_variant_unref (v);

  return g_variant_new_from_data (G_VARIANT_TYPE ("(a(uay)aq)"), buf, sz,
                                  TRUE, g_free, buf);
}

int
main (void)
{
  g_print ("== stored-print round trip ==\n");

  {
    g_autoptr(GArray) in = make_templates (25);
    guint16 flat[NPX];
    guint flat_n = 0;
    guint16 flat_back[NPX];
    g_autoptr(GVariant) stored = NULL;
    g_autoptr(GArray) out = NULL;

    for (guint i = 0; i < NPX; i++)
      flat[i] = (guint16) (i % 4096);

    stored = through_storage (goodixspi_templates_serialise (in, flat, 8));
    out = goodixspi_templates_deserialise (stored, flat_back, &flat_n);

    check (out != NULL, "25 templates survive storage");
    check (out && out->len == 25, "template count preserved");
    check (out && memcmp (&g_array_index (out, GoodixSpiTemplate, 0),
                          &g_array_index (in, GoodixSpiTemplate, 0),
                          sizeof (GoodixSpiTemplate)) == 0,
           "first template byte-identical");
    check (out && memcmp (&g_array_index (out, GoodixSpiTemplate, 24),
                          &g_array_index (in, GoodixSpiTemplate, 24),
                          sizeof (GoodixSpiTemplate)) == 0,
           "last template byte-identical");
    check (flat_n == 1, "flat-field reference reported present");
    check (memcmp (flat_back, flat, sizeof (flat)) == 0,
           "flat-field reference byte-identical");
  }

  /* A print enrolled before a reference was ever learned must still load,
   * reporting that it has none rather than handing back uninitialised
   * memory as a reference. */
  {
    g_autoptr(GArray) in = make_templates (3);
    guint16 flat_back[NPX];
    guint flat_n = 99;
    g_autoptr(GVariant) stored = NULL;
    g_autoptr(GArray) out = NULL;

    memset (flat_back, 0xAB, sizeof (flat_back));
    stored = through_storage (goodixspi_templates_serialise (in, NULL, 0));
    out = goodixspi_templates_deserialise (stored, flat_back, &flat_n);

    check (out != NULL && out->len == 3, "print without a reference still loads");
    check (flat_n == 0, "absent reference reported as absent");
  }

  /* Anything not written by this driver must be rejected, not misparsed. */
  {
    g_autoptr(GVariant) alien = g_variant_ref_sink (g_variant_new ("(is)", 42, "nope"));
    guint flat_n = 99;
    GArray *out = goodixspi_templates_deserialise (alien, NULL, &flat_n);

    check (out == NULL, "foreign payload rejected");
    check (flat_n == 0, "foreign payload reports no reference");
    check (goodixspi_templates_deserialise (NULL, NULL, NULL) == NULL,
           "NULL payload rejected");
  }

  g_print ("\n%s\n", failures ? "FAILURES" : "all checks passed");
  return failures ? 1 : 0;
}
