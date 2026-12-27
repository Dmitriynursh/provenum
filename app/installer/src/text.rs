//! Текст: шрифт Onest (OFL-1.1) встроен в программу. Знаки формирует rustybuzz (кернинг, лигатуры), контуры рисует tiny-skia
//! с дробным положением, поэтому текст одинаково чёткий при любом масштабе экрана.

use rustybuzz::{Face, UnicodeBuffer};
use std::cell::RefCell;
use std::collections::HashMap;
use tiny_skia::{FillRule, Paint, Path, PathBuilder, Pixmap, Transform};

static REGULAR: &[u8] = include_bytes!("../assets/Onest-400.ttf");
static SEMIBOLD: &[u8] = include_bytes!("../assets/Onest-600.ttf");

#[derive(Clone, Copy, PartialEq, Eq, Hash, Debug)]
pub enum Weight {
    Regular,
    Semibold,
}

pub struct Fonts {
    faces: [Face<'static>; 2],
    cache: RefCell<HashMap<(u8, u16), Option<Path>>>,
}

struct Outline(PathBuilder);
impl rustybuzz::ttf_parser::OutlineBuilder for Outline {
    fn move_to(&mut self, x: f32, y: f32) { self.0.move_to(x, y) }
    fn line_to(&mut self, x: f32, y: f32) { self.0.line_to(x, y) }
    fn quad_to(&mut self, x1: f32, y1: f32, x: f32, y: f32) { self.0.quad_to(x1, y1, x, y) }
    fn curve_to(&mut self, x1: f32, y1: f32, x2: f32, y2: f32, x: f32, y: f32) { self.0.cubic_to(x1, y1, x2, y2, x, y) }
    fn close(&mut self) { self.0.close() }
}

pub struct Glyph {
    pub id: u16,
    /// Смещение от начала строки в пикселях.
    pub x: f32,
}

pub struct Run {
    pub glyphs: Vec<Glyph>,
    pub width: f32,
}

impl Fonts {
    pub fn new() -> Fonts {
        let f = |d: &'static [u8]| Face::from_slice(d, 0).expect("встроенный шрифт");
        Fonts { faces: [f(REGULAR), f(SEMIBOLD)], cache: RefCell::new(HashMap::new()) }
    }

    fn face(&self, w: Weight) -> &Face<'static> {
        &self.faces[w as usize]
    }

    /// Разметка строки. `px` — размер в пикселях устройства, `tracking` — межбуквенный пробел в долях em.
    pub fn shape(&self, w: Weight, px: f32, tracking: f32, s: &str) -> Run {
        let face = self.face(w);
        let mut buf = UnicodeBuffer::new();
        buf.push_str(s);
        buf.guess_segment_properties();
        let out = rustybuzz::shape(face, &[], buf);
        let k = px / face.units_per_em() as f32;
        let mut x = 0.0;
        let mut glyphs = Vec::with_capacity(out.len());
        for (i, p) in out.glyph_infos().iter().zip(out.glyph_positions()) {
            glyphs.push(Glyph { id: i.glyph_id as u16, x: x + p.x_offset as f32 * k });
            x += p.x_advance as f32 * k + tracking * px;
        }
        Run { glyphs, width: (x - tracking * px).max(0.0) }
    }

    pub fn width(&self, w: Weight, px: f32, tracking: f32, s: &str) -> f32 {
        self.shape(w, px, tracking, s).width
    }

    /// Базовая линия строки высотой `lh` с верхом в `top`, как в вёрстке: текст по центру строки.
    pub fn baseline(&self, w: Weight, px: f32, lh: f32, top: f32) -> f32 {
        let f = self.face(w);
        let k = px / f.units_per_em() as f32;
        let (a, d) = (f.ascender() as f32 * k, f.descender() as f32 * k);
        top + (lh - (a - d)) / 2.0 + a
    }

    /// Нарисовать строку, `y` — базовая линия. Возвращает ширину.
    pub fn draw(&self, pm: &mut Pixmap, w: Weight, px: f32, tracking: f32, color: [u8; 4], x: f32, y: f32, s: &str) -> f32 {
        let run = self.shape(w, px, tracking, s);
        let face = self.face(w);
        let k = px / face.units_per_em() as f32;
        let mut paint = Paint::default();
        paint.set_color_rgba8(color[0], color[1], color[2], color[3]);
        paint.anti_alias = true;
        let y = y.round();
        for g in &run.glyphs {
            let mut c = self.cache.borrow_mut();
            let path = c.entry((w as u8, g.id)).or_insert_with(|| {
                let mut b = Outline(PathBuilder::new());
                face.outline_glyph(rustybuzz::ttf_parser::GlyphId(g.id), &mut b)?;
                b.0.finish()
            });
            if let Some(p) = path {
                pm.fill_path(p, &paint, FillRule::Winding, Transform::from_row(k, 0.0, 0.0, -k, x + g.x, y), None);
            }
        }
        run.width
    }

    /// Перенос по словам в заданную ширину. Явный `\n` — новая строка.
    pub fn wrap(&self, w: Weight, px: f32, s: &str, max: f32) -> Vec<String> {
        let mut lines = Vec::new();
        for para in s.split('\n') {
            let mut cur = String::new();
            for word in para.split(' ') {
                let t = if cur.is_empty() { word.to_string() } else { format!("{cur} {word}") };
                if cur.is_empty() || self.width(w, px, 0.0, &t) <= max {
                    cur = t;
                } else {
                    lines.push(std::mem::take(&mut cur));
                    cur = word.to_string();
                }
            }
            lines.push(cur);
        }
        lines
    }

    /// Обрезка посередине с многоточием (для длинных путей).
    pub fn ellipsize_middle(&self, w: Weight, px: f32, s: &str, max: f32) -> String {
        if self.width(w, px, 0.0, s) <= max {
            return s.to_string();
        }
        let chars: Vec<char> = s.chars().collect();
        let (mut a, mut b) = (chars.len() / 2, chars.len() / 2);
        loop {
            let t: String = chars[..a].iter().collect::<String>() + "…" + &chars[b..].iter().collect::<String>();
            if self.width(w, px, 0.0, &t) <= max || (a <= 1 && b >= chars.len() - 1) {
                return t;
            }
            if a >= chars.len() - b && a > 1 { a -= 1 } else if b < chars.len() - 1 { b += 1 } else { a -= 1 }
        }
    }
}
