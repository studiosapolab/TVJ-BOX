#version 100
precision mediump float;
varying mediump vec2 v_texcoord;
uniform sampler2D tex;
uniform mediump float u_time;
uniform mediump float u_speed;
uniform mediump float u_zoom;
uniform mediump float u_rot;
uniform mediump float u_aspect;
uniform mediump float u_amt;

void main() {
    vec2 p = (v_texcoord - vec2(0.5)) * vec2(u_aspect, 1.0);
    float r = max(length(p), 0.0001);
    float zoom = 1.5 + 1.5 * clamp(u_zoom, 0.0, 1.0);
    float lz = log(zoom);
    float lr = log(r / 0.055) / lz + u_time * 0.10 * u_speed;
    float k = floor(lr);
    float f = fract(lr);
    float sr = 0.055 * exp(f * lz);
    float sa = atan(p.y, p.x) + k * u_rot * 6.28318;
    vec2 q = vec2(cos(sa), sin(sa)) * sr;
    vec2 uv = vec2(0.5) + q / vec2(u_aspect, 1.0);
    vec3 col = texture2D(tex, clamp(uv, vec2(0.0), vec2(1.0))).rgb;
    float edge = smoothstep(0.0, 0.08, f) * smoothstep(1.0, 0.92, f);
    col *= mix(0.72, 1.0, edge);
    col += (1.0 - edge) * vec3(0.06, 0.05, 0.10) * u_amt;
    gl_FragColor = vec4(clamp(col, 0.0, 1.0), 1.0);
}
