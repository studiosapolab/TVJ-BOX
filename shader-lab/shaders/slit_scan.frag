#version 100
precision mediump float;
varying mediump vec2 v_texcoord;
uniform sampler2D tex;
uniform mediump float u_time;
uniform mediump float u_rows;
uniform mediump float u_speed;
uniform mediump float u_amt;
uniform mediump float u_split;

// Slit-scan / time melt: bande orizzontali con shift x ondulatorio,
// jitter a scatti e separazione RGB (3 tap).
float hash(vec2 p) {
    return fract(sin(dot(p, vec2(12.9898, 78.233))) * 43.5453);
}

void main() {
    float rows = max(2.0, floor(u_rows + 0.5));
    float row = floor(v_texcoord.y * rows);
    float t = u_time * u_speed;
    float wob = sin(row * 0.61 + t * 2.2) * 0.6 + sin(row * 1.37 - t * 1.4) * 0.4;
    float jit = hash(vec2(row, floor(t * 3.0))) - 0.5;
    float amt = clamp(u_amt, 0.0, 1.5);
    vec2 uv = v_texcoord;
    uv.x = fract(uv.x + wob * 0.12 * amt + jit * 0.06 * amt);
    float sh = 0.010 * clamp(u_split, 0.0, 4.0) * amt * (0.6 + 0.4 * sin(row * 0.7 + t * 3.0));
    vec2 cuv = clamp(uv, vec2(0.0), vec2(1.0));
    vec3 col;
    col.r = texture2D(tex, vec2(fract(uv.x + sh), cuv.y)).r;
    col.g = texture2D(tex, cuv).g;
    col.b = texture2D(tex, vec2(fract(uv.x - sh), cuv.y)).b;
    float band = 0.86 + 0.14 * sin(row * 1.9 + t * 4.0);
    col *= band;
    gl_FragColor = vec4(clamp(col, 0.0, 1.0), 1.0);
}
