import textureUrl from "./assets/blue-marble-2002.jpg";

// NASA Blue Marble (2002), NASA GSFC / Reto Stöckli and Robert Simmon.
// https://assets.science.nasa.gov/content/dam/science/esd/eo/content-feature/bluemarble/images/land_ocean_ice_cloud_2048.jpg
// This is a bundled historical land/ocean/cloud composite, independent of the simulation.
let earthImage: Promise<HTMLImageElement> | undefined;
export function loadEarthImage(): Promise<HTMLImageElement> {
  if (!earthImage) {
    earthImage = new Promise((resolve, reject) => {
      const image = new Image();
      image.onload = () => resolve(image);
      image.onerror = () =>
        reject(new Error("Unable to read the local Earth texture"));
      image.src = textureUrl;
    });
  }
  return earthImage;
}

const fragment = `
precision highp float;
uniform vec2 view;
uniform float size;
uniform sampler2D surface;
void main(){
  vec2 p = gl_FragCoord.xy * (2.0 / size) - 1.0;
  float rr = dot(p,p);
  if(rr >= 1.0){gl_FragColor=vec4(0.0);return;}
  vec3 n = vec3(p,sqrt(1.0-rr));
  float sy = clamp(n.y*cos(view.y) + n.z*sin(view.y),-1.0,1.0);
  float front = n.z*cos(view.y) - n.y*sin(view.y);
  float longitude = atan(n.x,front) + view.x;
  vec2 uv = vec2(0.5+longitude/6.2831853,0.5-asin(sy)/3.14159265);
  vec3 source = texture2D(surface,uv).rgb;
  float luma = dot(source,vec3(0.26,0.54,0.2));
  float light = dot(n,vec3(-0.622,0.501,0.602));
  float day = smoothstep(-0.20,0.88,light);
  vec3 albedo = mix(source,vec3(luma*0.65,luma*0.90,luma*1.14),0.35);
  vec3 color = albedo*(0.135+0.91*day) + vec3(0.002,0.018,0.048)*(0.63+day);
  float rim = pow(1.0-n.z,3.1) * (0.15+0.85*day);
  color += vec3(0.19,0.56,0.85)*rim;
  float alpha = 1.0-smoothstep(1.0-2.0/size,1.0,sqrt(rr));
  gl_FragColor = vec4(color,alpha);
}`;

type Painter = {
  paint: (size: number, lon: number, lat: number) => HTMLCanvasElement;
  release: () => void;
};

function gpuPainter(image: HTMLImageElement): Painter | null {
  const canvas = document.createElement("canvas");
  const gl = canvas.getContext("webgl", {
    alpha: true,
    depth: false,
    antialias: false,
    premultipliedAlpha: false,
  });
  if (!gl) return null;
  const program = gl.createProgram();
  if (!program) return null;
  const shaders = [
    [
      gl.VERTEX_SHADER,
      "attribute vec2 position;void main(){gl_Position=vec4(position,0.,1.);}",
    ],
    [gl.FRAGMENT_SHADER, fragment],
  ] as const;
  for (const [type, source] of shaders) {
    const shader = gl.createShader(type)!;
    gl.shaderSource(shader, source);
    gl.compileShader(shader);
    gl.attachShader(program, shader);
    gl.deleteShader(shader);
  }
  gl.linkProgram(program);
  if (!gl.getProgramParameter(program, gl.LINK_STATUS)) {
    gl.deleteProgram(program);
    gl.getExtension("WEBGL_lose_context")?.loseContext();
    return null;
  }
  gl.useProgram(program);
  const points = gl.createBuffer();
  gl.bindBuffer(gl.ARRAY_BUFFER, points);
  gl.bufferData(
    gl.ARRAY_BUFFER,
    new Float32Array([-1, -1, 3, -1, -1, 3]),
    gl.STATIC_DRAW,
  );
  const position = gl.getAttribLocation(program, "position");
  gl.enableVertexAttribArray(position);
  gl.vertexAttribPointer(position, 2, gl.FLOAT, false, 0, 0);
  const texture = gl.createTexture();
  gl.bindTexture(gl.TEXTURE_2D, texture);
  gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGB, gl.RGB, gl.UNSIGNED_BYTE, image);
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
  gl.texParameteri(
    gl.TEXTURE_2D,
    gl.TEXTURE_MIN_FILTER,
    gl.LINEAR_MIPMAP_LINEAR,
  );
  gl.generateMipmap(gl.TEXTURE_2D);
  const view = gl.getUniformLocation(program, "view");
  const resolution = gl.getUniformLocation(program, "size");
  return {
    paint(size, lon, lat) {
      if (gl.isContextLost()) throw new Error("context lost");
      if (canvas.width !== size || canvas.height !== size)
        canvas.width = canvas.height = size;
      gl.viewport(0, 0, size, size);
      gl.uniform2f(view, lon, lat);
      gl.uniform1f(resolution, size);
      gl.drawArrays(gl.TRIANGLES, 0, 3);
      return canvas;
    },
    release() {
      gl.deleteBuffer(points);
      gl.deleteTexture(texture);
      gl.deleteProgram(program);
      gl.getExtension("WEBGL_lose_context")?.loseContext();
    },
  };
}

// Orthographic ray/sphere intersection and inverse camera rotation mirror the
// shader. This keeps the geographic view draggable on displays without WebGL.
function softwarePainter(image: HTMLImageElement): Painter {
  const source = document.createElement("canvas");
  source.width = image.width;
  source.height = image.height;
  const sourceCtx = source.getContext("2d", { willReadFrequently: true })!;
  sourceCtx.drawImage(image, 0, 0);
  const tex = sourceCtx.getImageData(0, 0, source.width, source.height).data;
  const canvas = document.createElement("canvas");
  const ctx = canvas.getContext("2d")!;
  return {
    paint(requestedSize, lon, lat) {
      const size = Math.min(600, requestedSize);
      if (canvas.width !== size || canvas.height !== size)
        canvas.width = canvas.height = size;
      const pixels = ctx.createImageData(size, size);
      const data = pixels.data;
      const cos = Math.cos(lat);
      const sin = Math.sin(lat);
      for (let iy = 0; iy < size; iy++) {
        const y = 1 - (2 * (iy + 0.5)) / size;
        for (let ix = 0; ix < size; ix++) {
          const x = (2 * (ix + 0.5)) / size - 1;
          const rr = x * x + y * y;
          if (rr >= 1) continue;
          const z = Math.sqrt(1 - rr);
          const u =
            0.5 + (Math.atan2(x, z * cos - y * sin) + lon) / (2 * Math.PI);
          const v =
            0.5 -
            Math.asin(Math.max(-1, Math.min(1, y * cos + z * sin))) / Math.PI;
          const tx = Math.floor((u - Math.floor(u)) * source.width);
          const ty = Math.min(source.height - 1, Math.floor(v * source.height));
          const si = 4 * (ty * source.width + tx);
          const di = 4 * (iy * size + ix);
          const lum = tex[si] * 0.26 + tex[si + 1] * 0.54 + tex[si + 2] * 0.2;
          let day = Math.min(
            1,
            Math.max(0, (-0.622 * x + 0.501 * y + 0.602 * z + 0.2) / 1.08),
          );
          day = day * day * (3 - 2 * day);
          const light = 0.135 + 0.91 * day;
          const rim = 255 * (1 - z) ** 3.1 * (0.15 + 0.85 * day);
          data[di] =
            (tex[si] * 0.65 + lum * 0.2275) * light +
            0.51 * (0.63 + day) +
            rim * 0.19;
          data[di + 1] =
            (tex[si + 1] * 0.65 + lum * 0.315) * light +
            4.59 * (0.63 + day) +
            rim * 0.56;
          data[di + 2] =
            (tex[si + 2] * 0.65 + lum * 0.399) * light +
            12.24 * (0.63 + day) +
            rim * 0.85;
          data[di + 3] = Math.min(1, ((1 - Math.sqrt(rr)) * size) / 2) * 255;
        }
      }
      ctx.putImageData(pixels, 0, 0);
      return canvas;
    },
    release() {
      canvas.width = source.width = 0;
    },
  };
}

export function createEarthSurface(image: HTMLImageElement) {
  let painter = gpuPainter(image) ?? softwarePainter(image);
  const snapshot = document.createElement("canvas");
  const ctx = snapshot.getContext("2d")!;
  let previousLon = NaN;
  let previousLat = NaN;
  return {
    get(size: number, lon: number, lat: number) {
      if (size === snapshot.width && previousLon === lon && previousLat === lat)
        return snapshot;
      let source: HTMLCanvasElement;
      try {
        source = painter.paint(size, lon, lat);
      } catch {
        painter.release();
        painter = softwarePainter(image);
        source = painter.paint(size, lon, lat);
      }
      if (snapshot.width !== size || snapshot.height !== size)
        snapshot.width = snapshot.height = size;
      ctx.clearRect(0, 0, size, size);
      ctx.drawImage(source, 0, 0, size, size);
      previousLon = lon;
      previousLat = lat;
      return snapshot;
    },
    release() {
      painter.release();
      snapshot.width = 0;
    },
  };
}
