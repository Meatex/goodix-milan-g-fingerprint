/* Offline matcher for goodixspi frames.
 *
 * fprintd tells us "no match" and nothing else.  This runs the exact same
 * machinery libfprint uses - NBIS mindtct for minutiae, bozorth3 for the
 * comparison - directly over captured raw frames, so we can see the actual
 * scores and whether they clear the driver's bz3_threshold.
 *
 * It also lets us change one variable at a time.  The 12-bit samples have to
 * be reduced to 8 bits somehow, and the driver currently shifts right by 4.
 * Whether that costs us minutiae is measurable, not arguable: run the same
 * frames through both mappings and compare counts and scores.
 *
 * Build (against the tree we already build the driver from):
 *   see tools/build-img-match.sh
 *
 * Usage:
 *   img_match [--map shift|stretch] frame1.bin frame2.bin ...
 *
 * Frames are the raw 17956-byte wire buffers the driver writes when
 * GOODIXSPI_DUMP_FRAME is set.
 */

#include <glib.h>
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "fp-image.h"
#include "fpi-image.h"
#include "nbis/include/lfs.h"
#include "nbis/include/bozorth.h"

/* Geometry and framing, identical to the driver. */
#define WIRE_LINES        176
#define PIXELS_PER_LINE   54
#define IMG_WIDTH         WIRE_LINES
#define IMG_HEIGHT        PIXELS_PER_LINE
#define PIXEL_COUNT       (WIRE_LINES * PIXELS_PER_LINE)
#define ROW_STRIDE        102
#define PAYLOAD_LEN       17952
#define FRAME_LEN         17956

typedef enum
{
  MAP_SHIFT,       /* what the driver does today: sample >> 4 */
  MAP_STRETCH,     /* percentile stretch across the frame's own range */
  MAP_HIGHPASS,    /* subtract a blurred estimate of the static background */
  MAP_BASE,        /* subtract a real clear-platen reference frame */
  MAP_ENHANCE,     /* destripe + local contrast normalisation */
} MapMode;

/* 12-bit unpack plus wire-to-image transpose, byte-for-byte the same as
 * goodixspi_unpack_frame() - including the odd 4-byte tail case - so that what
 * we score here is exactly what the driver hands to libfprint. */
static void
unpack_frame (const guint8 *raw, guint16 *out)
{
  for (guint line = 0; line < WIRE_LINES; line++)
    {
      const guint8 *row = raw + line * ROW_STRIDE;
      guint x = 0, pos = 0;

      while (x < PIXELS_PER_LINE)
        {
          if (PIXELS_PER_LINE - x == 2)
            {
              guint8 b0 = row[pos + 0], b1 = row[pos + 1], b3 = row[pos + 3];

              out[(x + 0) * WIRE_LINES + line] = ((guint16) (b0 & 0x0F) << 8) | b1;
              out[(x + 1) * WIRE_LINES + line] = ((guint16) b3 << 4) | (b0 >> 4);
              x += 2;
              pos += 4;
            }
          else
            {
              guint8 b0 = row[pos + 0], b1 = row[pos + 1], b2 = row[pos + 2];
              guint8 b3 = row[pos + 3], b4 = row[pos + 4], b5 = row[pos + 5];

              out[(x + 0) * WIRE_LINES + line] = ((guint16) (b0 & 0x0F) << 8) | b1;
              out[(x + 1) * WIRE_LINES + line] = ((guint16) b3 << 4) | (b0 >> 4);
              out[(x + 2) * WIRE_LINES + line] = ((guint16) (b5 & 0x0F) << 8) | b2;
              out[(x + 3) * WIRE_LINES + line] = ((guint16) b4 << 4) | (b5 >> 4);
              x += 4;
              pos += 6;
            }
        }
    }
}

static int
cmp_u16 (const void *a, const void *b)
{
  guint16 x = *(const guint16 *) a, y = *(const guint16 *) b;

  return (x > y) - (x < y);
}

/* Percentile bounds rather than min/max: a couple of dead pixels sit at 0 and
 * a couple saturate, and letting those two set the scale is exactly how the
 * useful range gets squeezed into a fraction of the byte. */
static void
percentile_bounds (const guint16 *px, guint16 *lo, guint16 *hi)
{
  guint16 *sorted = g_memdup2 (px, PIXEL_COUNT * sizeof (guint16));

  qsort (sorted, PIXEL_COUNT, sizeof (guint16), cmp_u16);
  *lo = sorted[(guint) (PIXEL_COUNT * 0.02)];
  *hi = sorted[(guint) (PIXEL_COUNT * 0.98)];
  g_free (sorted);
}

/* Estimate the static background by box-blurring well past the ridge period
 * (~7 px here) and keeping only what differs from it. This stands in for the
 * vendor's stored base image: it cannot remove per-pixel offsets the way a real
 * reference frame does, but if fixed-pattern background is what buries the
 * ridges, it shows up immediately as a jump in minutiae. */
static void
highpass (const guint16 *in, gint *out, guint radius)
{
  for (guint y = 0; y < IMG_HEIGHT; y++)
    {
      for (guint x = 0; x < IMG_WIDTH; x++)
        {
          guint x0 = x > radius ? x - radius : 0;
          guint x1 = MIN (x + radius, IMG_WIDTH - 1);
          guint y0 = y > radius ? y - radius : 0;
          guint y1 = MIN (y + radius, IMG_HEIGHT - 1);
          gint64 sum = 0;
          guint n = 0;

          for (guint yy = y0; yy <= y1; yy++)
            for (guint xx = x0; xx <= x1; xx++)
              {
                sum += in[yy * IMG_WIDTH + xx];
                n++;
              }
          out[y * IMG_WIDTH + x] = (gint) in[y * IMG_WIDTH + x] - (gint) (sum / n);
        }
    }
}

/* Everything before the first '-' is the finger label. */
static gchar *
label_of (const gchar *basename)
{
  const gchar *dash = strchr (basename, '-');

  return dash ? g_strndup (basename, dash - basename) : g_strdup (basename);
}

static int
cmp_int (const void *a, const void *b)
{
  gint x = *(const gint *) a, y = *(const gint *) b;

  return (x > y) - (x < y);
}

/* Destripe, then normalise contrast locally.
 *
 * Two things are wrong with the raw frame, both visible in its statistics.
 * First, per-wire-line and per-pixel-index offsets: the mean of each column
 * varies far more than ridge contrast does, so the image carries a fixed
 * grid pattern. Removing the row and column means kills that without touching
 * ridge detail, which lives at a much shorter period.
 *
 * Second, contact is uneven - one end of the platen reads far stronger than
 * the other, so any global mapping leaves half the image flat. Dividing by the
 * local standard deviation gives every region the same contrast, which is what
 * mindtct needs to trace ridges across the whole frame.
 */
static void
enhance (const guint16 *in, gint *out)
{
  gdouble col_mean[IMG_WIDTH] = { 0 }, row_mean[IMG_HEIGHT] = { 0 };
  gdouble total = 0;
  g_autofree gdouble *flat = g_new0 (gdouble, PIXEL_COUNT);
  const gint win = 7;   /* +-7 px: comfortably wider than the ~9 px ridge period */

  for (guint y = 0; y < IMG_HEIGHT; y++)
    for (guint x = 0; x < IMG_WIDTH; x++)
      {
        gdouble v = in[y * IMG_WIDTH + x];

        col_mean[x] += v / IMG_HEIGHT;
        row_mean[y] += v / IMG_WIDTH;
        total += v / PIXEL_COUNT;
      }

  for (guint y = 0; y < IMG_HEIGHT; y++)
    for (guint x = 0; x < IMG_WIDTH; x++)
      flat[y * IMG_WIDTH + x] = in[y * IMG_WIDTH + x]
                                - col_mean[x] - row_mean[y] + total;

  for (gint y = 0; y < (gint) IMG_HEIGHT; y++)
    {
      for (gint x = 0; x < (gint) IMG_WIDTH; x++)
        {
          gdouble sum = 0, sqsum = 0, mean, var, sd, v;
          guint n = 0;

          for (gint yy = MAX (0, y - win); yy <= MIN ((gint) IMG_HEIGHT - 1, y + win); yy++)
            for (gint xx = MAX (0, x - win); xx <= MIN ((gint) IMG_WIDTH - 1, x + win); xx++)
              {
                gdouble p = flat[yy * IMG_WIDTH + xx];

                sum += p;
                sqsum += p * p;
                n++;
              }

          mean = sum / n;
          var = sqsum / n - mean * mean;
          sd = var > 1.0 ? sqrt (var) : 1.0;
          v = (flat[y * IMG_WIDTH + x] - mean) / sd;
          out[y * IMG_WIDTH + x] = (gint) (128.0 + 48.0 * v);
        }
    }
}

/* Bilinear resample. The sensor samples 176 points along one axis and 54
 * along the other; if those two pitches differ - and the measured ridge
 * period says they do, ~17 px across wire lines versus no periodicity at all
 * within 16 px along the other - then the delivered image is geometrically
 * squashed. NBIS assumes isotropic pixels at roughly 500 dpi, so it cannot
 * trace ridge flow through that distortion. Resampling to the true aspect is
 * the test. */
static void
resample (const guint8 *src, guint sw, guint sh,
          guint8 *dst, guint dw, guint dh)
{
  for (guint y = 0; y < dh; y++)
    {
      gdouble sy = (y + 0.5) * sh / dh - 0.5;
      gint y0 = (gint) floor (sy);
      gdouble fy = sy - y0;

      for (guint x = 0; x < dw; x++)
        {
          gdouble sx = (x + 0.5) * sw / dw - 0.5;
          gint x0 = (gint) floor (sx);
          gdouble fx = sx - x0;
          gint xa = CLAMP (x0, 0, (gint) sw - 1), xb = CLAMP (x0 + 1, 0, (gint) sw - 1);
          gint ya = CLAMP (y0, 0, (gint) sh - 1), yb = CLAMP (y0 + 1, 0, (gint) sh - 1);
          gdouble v = src[ya * sw + xa] * (1 - fx) * (1 - fy)
                      + src[ya * sw + xb] * fx * (1 - fy)
                      + src[yb * sw + xa] * (1 - fx) * fy
                      + src[yb * sw + xb] * fx * fy;

          dst[y * dw + x] = (guint8) CLAMP ((gint) (v + 0.5), 0, 255);
        }
    }
}

static guint out_w = IMG_WIDTH, out_h = IMG_HEIGHT;

static FpImage *
frame_to_image (const guint8 *raw, MapMode mode, const guint16 *base,
                guint *used_range)
{
  g_autofree guint16 *px = g_malloc0 (PIXEL_COUNT * sizeof (guint16));
  g_autofree gint *diff = NULL;
  FpImage *img = fp_image_new (out_w, out_h);
  g_autofree guint8 *full = g_malloc0 (PIXEL_COUNT);
  guint8 seen_lo = 255, seen_hi = 0;
  guint16 lo = 0, hi = 4095;
  gint dlo = 0, dhi = 1;

  unpack_frame (raw, px);

  if (mode == MAP_STRETCH)
    {
      percentile_bounds (px, &lo, &hi);
      if (hi <= lo)
        hi = lo + 1;
    }
  else if (mode == MAP_HIGHPASS || mode == MAP_BASE || mode == MAP_ENHANCE)
    {
      g_autofree gint *sorted = NULL;

      diff = g_new0 (gint, PIXEL_COUNT);
      if (mode == MAP_HIGHPASS)
        highpass (px, diff, 10);
      else if (mode == MAP_ENHANCE)
        enhance (px, diff);
      else
        for (guint i = 0; i < PIXEL_COUNT; i++)
          diff[i] = (gint) px[i] - (gint) base[i];

      sorted = g_memdup2 (diff, PIXEL_COUNT * sizeof (gint));
      qsort (sorted, PIXEL_COUNT, sizeof (gint), cmp_int);
      dlo = sorted[(guint) (PIXEL_COUNT * 0.02)];
      dhi = sorted[(guint) (PIXEL_COUNT * 0.98)];
      if (dhi <= dlo)
        dhi = dlo + 1;
    }

  for (guint i = 0; i < PIXEL_COUNT; i++)
    {
      guint8 v;

      if (mode == MAP_SHIFT)
        {
          v = (guint8) (px[i] >> 4);
        }
      else if (mode == MAP_STRETCH)
        {
          gint t = ((gint) px[i] - lo) * 255 / (hi - lo);

          v = (guint8) CLAMP (t, 0, 255);
        }
      else
        {
          gint t = (diff[i] - dlo) * 255 / (dhi - dlo);

          v = (guint8) CLAMP (t, 0, 255);
        }
      full[i] = v;
      seen_lo = MIN (seen_lo, v);
      seen_hi = MAX (seen_hi, v);
    }

  if (out_w == IMG_WIDTH && out_h == IMG_HEIGHT)
    memcpy (img->data, full, PIXEL_COUNT);
  else
    resample (full, IMG_WIDTH, IMG_HEIGHT, img->data, out_w, out_h);

  img->flags = FPI_IMAGE_COLORS_INVERTED;
  *used_range = seen_hi - seen_lo;
  return img;
}

/* Read a binary PGM. Lets us run reference images of any size through the
 * identical NBIS path, which is the only way to tell "our images are bad"
 * apart from "this window is too small for NBIS". */
static guint8 *
read_pgm (const char *path, guint *w, guint *h)
{
  g_autofree gchar *data = NULL;
  gsize len = 0;
  g_autoptr(GError) error = NULL;
  const gchar *p;
  guint vals[3];
  guint got = 0;

  if (!g_file_get_contents (path, &data, &len, &error))
    {
      g_printerr ("  %s: %s\n", path, error->message);
      return NULL;
    }
  if (len < 3 || data[0] != 'P' || data[1] != '5')
    {
      g_printerr ("  %s: not a binary PGM\n", path);
      return NULL;
    }

  p = data + 2;
  while (got < 3)
    {
      while (*p && (g_ascii_isspace (*p) || *p == '#'))
        {
          if (*p == '#')
            while (*p && *p != '\n')
              p++;
          else
            p++;
        }
      vals[got++] = (guint) g_ascii_strtoull (p, (gchar **) &p, 10);
    }
  p++;   /* single whitespace byte after maxval */

  *w = vals[0];
  *h = vals[1];
  if ((gsize) (p - data) + (gsize) *w * *h > len)
    {
      g_printerr ("  %s: truncated pixel data\n", path);
      return NULL;
    }
  return (guint8 *) g_memdup2 (p, (gsize) *w * *h);
}

static guint8 *
read_frame (const char *path)
{
  gchar *contents = NULL;
  gsize len = 0;
  g_autoptr(GError) error = NULL;

  if (!g_file_get_contents (path, &contents, &len, &error))
    {
      g_printerr ("  %s: %s\n", path, error->message);
      return NULL;
    }
  if (len < PAYLOAD_LEN)
    {
      g_printerr ("  %s: %" G_GSIZE_FORMAT " bytes, need at least %d\n",
                  path, len, PAYLOAD_LEN);
      g_free (contents);
      return NULL;
    }
  return (guint8 *) contents;
}

/* fp_image_detect_minutiae() is async because NBIS is slow; there is no sync
 * entry point, so drive it with a private main loop. */
typedef struct
{
  GMainLoop *loop;
  gboolean   ok;
} DetectCtx;

static void
on_detected (GObject *source, GAsyncResult *res, gpointer user_data)
{
  DetectCtx *ctx = user_data;
  g_autoptr(GError) error = NULL;

  ctx->ok = fp_image_detect_minutiae_finish (FP_IMAGE (source), res, &error);
  if (!ctx->ok && error)
    g_printerr ("    minutiae detection failed: %s\n", error->message);
  g_main_loop_quit (ctx->loop);
}

static gboolean
detect_minutiae_sync (FpImage *img)
{
  DetectCtx ctx = { g_main_loop_new (NULL, FALSE), FALSE };

  fp_image_detect_minutiae (img, NULL, on_detected, &ctx);
  g_main_loop_run (ctx.loop);
  g_main_loop_unref (ctx.loop);
  return ctx.ok;
}

/* sort_x_y comes from NBIS (bozorth.h): use the library's own ordering so the
 * xyt we build is byte-identical to the one libfprint would build. */

/* Same conversion libfprint performs in fpi_print_add_from_image(), inlined
 * here so we can score with bozorth directly and read the number out, instead
 * of only learning whether it cleared a threshold. */
static struct xyt_struct *
image_to_xyt (FpImage *img, guint *n_minutiae)
{
  GPtrArray *minutiae = fp_image_get_minutiae (img);
  struct minutiae_struct c[MAX_FILE_MINUTIAE];
  struct xyt_struct *xyt;
  guint nmin;

  *n_minutiae = minutiae ? minutiae->len : 0;
  if (!minutiae || minutiae->len == 0)
    return NULL;

  nmin = MIN (minutiae->len, MAX_BOZORTH_MINUTIAE);
  for (guint i = 0; i < nmin; i++)
    {
      struct fp_minutia *m = g_ptr_array_index (minutiae, i);

      lfs2nist_minutia_XYT (&c[i].col[0], &c[i].col[1], &c[i].col[2],
                            m, img->width, img->height);
      c[i].col[3] = (int) (m->reliability * 100.0 + 0.5);
      if (c[i].col[2] > 180)
        c[i].col[2] -= 360;
    }

  qsort (c, nmin, sizeof (struct minutiae_struct), sort_x_y);

  xyt = g_new0 (struct xyt_struct, 1);
  for (guint i = 0; i < nmin; i++)
    {
      xyt->xcol[i] = c[i].col[0];
      xyt->ycol[i] = c[i].col[1];
      xyt->thetacol[i] = c[i].col[2];
    }
  xyt->nrows = nmin;
  return xyt;
}

int
main (int argc, char **argv)
{
  MapMode mode = MAP_SHIFT;
  const char *mode_name = "shift";
  gint threshold = 24;
  gboolean verbose = FALSE;
  int first = 1;
  guint n = 0;

  g_autofree guint16 *base_px = NULL;

  while (first < argc && g_str_has_prefix (argv[first], "--"))
    {
      if (g_str_equal (argv[first], "--verbose"))
        {
          verbose = TRUE;
          first++;
          continue;
        }
      if (first + 1 >= argc)
        {
          g_printerr ("option '%s' needs a value\n", argv[first]);
          return 2;
        }
      if (g_str_equal (argv[first], "--map"))
        {
          mode_name = argv[first + 1];
          if (g_str_equal (mode_name, "stretch"))
            mode = MAP_STRETCH;
          else if (g_str_equal (mode_name, "highpass"))
            mode = MAP_HIGHPASS;
          else if (g_str_equal (mode_name, "base"))
            mode = MAP_BASE;
          else if (g_str_equal (mode_name, "enhance"))
            mode = MAP_ENHANCE;
          else if (!g_str_equal (mode_name, "shift"))
            {
              g_printerr ("unknown map mode '%s' "
                          "(shift|stretch|highpass|base)\n", mode_name);
              return 2;
            }
        }
      else if (g_str_equal (argv[first], "--out"))
        {
          if (sscanf (argv[first + 1], "%ux%u", &out_w, &out_h) != 2 ||
              !out_w || !out_h)
            {
              g_printerr ("--out wants WxH, e.g. 176x176\n");
              return 2;
            }
        }
      else if (g_str_equal (argv[first], "--threshold"))
        {
          threshold = atoi (argv[first + 1]);
        }
      else if (g_str_equal (argv[first], "--base"))
        {
          g_autofree guint8 *raw = read_frame (argv[first + 1]);

          if (!raw)
            return 2;
          base_px = g_malloc0 (PIXEL_COUNT * sizeof (guint16));
          unpack_frame (raw, base_px);
        }
      else
        {
          g_printerr ("unknown option '%s'\n", argv[first]);
          return 2;
        }
      first += 2;
    }

  if (mode == MAP_BASE && !base_px)
    {
      g_printerr ("--map base needs --base <clear-platen frame>\n");
      return 2;
    }

  if (first >= argc)
    {
      g_printerr ("usage: img_match [--map shift|stretch|highpass|base]"
                  " [--base clear.bin] frame.bin ...\n");
      return 2;
    }

  guint count = argc - first;

  struct xyt_struct **xyts = g_new0 (struct xyt_struct *, count);
  const char **names = g_new0 (const char *, count);

  g_print ("== minutiae extraction (map: %s, image %ux%u) ==\n",
           mode_name, out_w, out_h);

  for (int i = first; i < argc; i++)
    {
      g_autoptr(FpImage) img = NULL;
      g_autofree gchar *base = g_path_get_basename (argv[i]);
      struct xyt_struct *xyt;
      guint range = 0, nmin = 0;

      if (g_str_has_suffix (argv[i], ".pgm"))
        {
          guint pw = 0, ph = 0;
          g_autofree guint8 *pix = read_pgm (argv[i], &pw, &ph);

          if (!pix)
            continue;
          img = fp_image_new (pw, ph);
          memcpy (img->data, pix, (gsize) pw * ph);
          img->flags = 0;
          range = 255;
        }
      else
        {
          g_autofree guint8 *raw = read_frame (argv[i]);

          if (!raw)
            continue;
          img = frame_to_image (raw, mode, base_px, &range);
        }
      if (!detect_minutiae_sync (img))
        {
          g_print ("  %-26s 8-bit range %3u   detection FAILED\n", base, range);
          continue;
        }

      xyt = image_to_xyt (img, &nmin);
      {
        /* Mean NBIS reliability distinguishes "few but solid" minutiae from
         * "few and junk", which decides whether the sensor is merely small
         * or the image is genuinely unusable. */
        GPtrArray *mins = fp_image_get_minutiae (img);
        gdouble rel = 0;

        if (mins)
          for (guint k = 0; k < mins->len; k++)
            rel += ((struct fp_minutia *) g_ptr_array_index (mins, k))->reliability;
        g_print ("  %-26s 8-bit range %3u   minutiae %2u   mean reliability %.2f%s\n",
                 base, range, nmin, mins && mins->len ? rel / mins->len : 0.0,
                 xyt ? "" : "   (unusable)");
      }
      if (!xyt)
        continue;

      xyts[n] = xyt;
      names[n] = argv[i];
      n++;
    }

  if (n < 2)
    {
      g_print ("\nNeed at least two usable frames to score a match.\n");
      return n ? 0 : 1;
    }

  /* Genuine versus impostor, which is the only question that matters for
   * security. Frames are labelled by the part of the filename before the
   * first '-': same label means same finger, so a high-scoring pair across
   * labels is a false accept. Validating genuine matching alone - which is
   * all the earlier runs did - cannot detect a matcher that accepts
   * everything with ridges on it. */
  g_print ("\n== genuine vs impostor (driver threshold %d) ==\n", threshold);

  guint gen_n = 0, imp_n = 0, false_accept = 0, false_reject = 0;
  guint gen_min = G_MAXUINT, gen_max = 0, imp_min = G_MAXUINT, imp_max = 0;
  guint64 gen_sum = 0, imp_sum = 0;

  for (guint a = 0; a < n; a++)
    {
      for (guint b = a + 1; b < n; b++)
        {
          g_autofree gchar *na = g_path_get_basename (names[a]);
          g_autofree gchar *nb = g_path_get_basename (names[b]);
          g_autofree gchar *la = label_of (na);
          g_autofree gchar *lb = label_of (nb);
          gboolean same = g_str_equal (la, lb);
          int probe_len = bozorth_probe_init (xyts[a]);
          int score = bozorth_to_gallery (probe_len, xyts[a], xyts[b]);

          if (same)
            {
              gen_n++;
              gen_sum += score;
              gen_min = MIN (gen_min, (guint) score);
              gen_max = MAX (gen_max, (guint) score);
              if (score < threshold)
                false_reject++;
            }
          else
            {
              imp_n++;
              imp_sum += score;
              imp_min = MIN (imp_min, (guint) score);
              imp_max = MAX (imp_max, (guint) score);
              if (score >= threshold)
                {
                  false_accept++;
                  g_print ("  FALSE ACCEPT  %-18s vs %-18s score %d\n",
                           na, nb, score);
                }
            }
          if (verbose)
            g_print ("  %-9s %-18s vs %-18s score %3d\n",
                     same ? "genuine" : "impostor", na, nb, score);
        }
    }

  g_print ("\n== summary ==\n");
  if (gen_n)
    g_print ("  genuine : %2u pairs, score %u..%u, mean %.1f, %u below threshold\n",
             gen_n, gen_min, gen_max, (gdouble) gen_sum / gen_n, false_reject);
  else
    g_print ("  genuine : none - name frames <finger>-<n>.bin to get this\n");

  if (imp_n)
    g_print ("  impostor: %2u pairs, score %u..%u, mean %.1f, %u FALSE ACCEPTS\n",
             imp_n, imp_min, imp_max, (gdouble) imp_sum / imp_n, false_accept);
  else
    g_print ("  impostor: none - collect frames from a second finger\n");

  if (gen_n && imp_n)
    {
      g_print ("\n  separation: worst genuine %u vs best impostor %u -> %s\n",
               gen_min, imp_max,
               gen_min > imp_max ? "SEPARABLE" : "OVERLAPPING (insecure)");
      if (gen_min > imp_max)
        g_print ("  any threshold in %u..%u separates them cleanly\n",
                 imp_max + 1, gen_min);
      else
        g_print ("  no threshold separates these two distributions: the\n"
                 "  minutiae carry too little identity to be trusted\n");
    }

  return 0;
}
