import folium
from folium import plugins
from branca.colormap import linear
import branca.colormap as cm
import webbrowser
import numpy as np
import pandas as pd
import os

def split_trajectory_at_dateline(points, threshold=180.0):
    """
    在跨越国际日期变更线处分割轨迹
    保持原函数签名，最小化改动
    """
    if len(points) < 2:
        return [points]
    
    segments = []
    current_segment = [points[0]]
    
    for i in range(1, len(points)):
        prev_lon = points[i-1][1]
        curr_lon = points[i][1]

        prev_lat = points[i-1][0]
        curr_lat = points[i][0]
        
        # 检查是否跨越了国际日期变更线（经度差大于阈值）
        if abs(curr_lon - prev_lon) > threshold or abs(curr_lat - prev_lat) > 90:
            # 完成当前段
            if len(current_segment) > 1:
                segments.append(current_segment)
            # 开始新段
            current_segment = [points[i]]
        else:
            current_segment.append(points[i])
    
    if current_segment:
        segments.append(current_segment)
    
    return segments

def draw_advanced_trajectories(subpoint, map_obj,search_range):
    """高级版本：包含更多交互功能，添加经度0度跨越处理"""
    
    # 创建颜色映射
    names = list(subpoint.keys())
    colormap = linear.Set3_12.scale(0, len(names) - 1)
    
    # 为每条轨迹线添加特定类名
    trajectory_class = "trajectory-polyline"
    
    # 绘制每条轨迹
    feature_groups = {}
    
    for idx, (name, points) in enumerate(subpoint.items()):
        color = colormap(idx)
        
        # 为每条轨迹创建单独的图层组
        fg = folium.FeatureGroup(name=name)
        
        # 处理跨越国际日期变更线的轨迹
        segments = split_trajectory_at_dateline(points)
        
        for segment in segments:
            if len(segment) < 2:
                continue  # 跳过单点段
                
            # 绘制轨迹线，添加特定类名
            polyline = folium.PolyLine(
                segment,
                color=color,
                weight=4,  # 初始线宽设为4
                opacity=0.7,
                popup=folium.Popup(f'<b>{name}</b><br>点数: {len(segment)}', max_width=300),
                tooltip=name,
                className=trajectory_class  # 添加特定类名
            )
            polyline.add_to(fg)
        
        fg.add_to(map_obj)
        feature_groups[name] = fg
    
    # 添加图层控制
    folium.LayerControl().add_to(map_obj)
    
    # 添加图例
    legend_html = '''
    <div style="position: fixed; 
                bottom: 50px; right: 50px; width: 220px; 
                border:2px solid grey; z-index:9999; font-size:12px;
                background-color:white; opacity: 0.9; padding: 10px;">
    <h4 style="margin:0 0 10px 0;">轨迹图例</h4>
    '''
    
    for idx, name in enumerate(names):
        color = colormap(idx)
        legend_html += f'''
        <div style="margin:5px 0;">
            <span style="background:{color}; width:15px; height:15px; 
                        display:inline-block; margin-right:5px;"></span>
            {name}
        </div>
        '''
    
    legend_html += '</div>'
    map_obj.get_root().html.add_child(folium.Element(legend_html))
    
    # 创建自定义缩放控件
    map_name = map_obj.get_name()
    small_zoomlevel = 7
    small_line_width = search_range

    mid_zoomlevel = 9
    mid_line_width = search_range*3.9

    big_zoomlevel = 11
    big_line_width = search_range*15
    
    zoom_control_html = f"""
    <div style="position: fixed; 
                top: 10px; 
                right: 10px; 
                z-index: 1000;
                background: white;
                padding: 10px;
                border-radius: 5px;
                box-shadow: 0 2px 5px rgba(0,0,0,0.2);">
        <h4 style="margin: 0 0 10px 0; font-size: 14px;">缩放控制</h4>
        <button onclick="zoomToLevel(5)" style="margin: 2px; padding: 5px 10px; width: 100%; font-size: 12px;">轨迹视图</button>
        <button onclick="zoomToLevel({mid_zoomlevel})" style="margin: 2px; padding: 5px 10px; width: 100%; font-size: 12px;">幅宽视图</button>
    </div>

    <style>
    /* 调整Fullscreen控件位置 */
    .leaflet-control-fullscreen {{
        position: fixed !important;
        top: 10px !important;
        right: 180px !important; /* 根据缩放控件宽度调整 */
        z-index: 1000 !important;
    }}

    /* 调整MeasureControl控件位置 */
    .leaflet-control-measure {{
        position: fixed !important;
        top: 10px !important; /* 在Fullscreen控件下方 */
        right: 180px !important;
        z-index: 1000 !important;
    }}

    /* 调整默认控件容器的位置 */
    .leaflet-top.leaflet-right {{
        top: 60px !important;
        right: 180px !important;
    }}

    .trajectory-polyline {{
        transition: stroke-width 0.3s ease; /* 添加平滑过渡效果 */
    }}
    </style>

    <script>
    //当用户点击按钮时，将地图缩放到指定级别，并根据缩放级别调整轨迹线宽度。
    function zoomToLevel(level) {{
        var map = {map_name};
        map.setZoom(level);
        
        // 根据缩放级别调整轨迹线宽
        if (level < {mid_zoomlevel}) {{
            // 全国视图 - 细线
            adjustTrajectoryWidth(4);
        }} else if (level >= {mid_zoomlevel}) {{
            // 城市视图 - 粗线
            adjustTrajectoryWidth({mid_line_width});
        }}
    }}
    
    function adjustTrajectoryWidth(width) {{
        // 只选择具有特定类名的轨迹线
        var trajectoryLines = document.querySelectorAll('path.{trajectory_class}');
        
        trajectoryLines.forEach(function(line) {{
            // 只修改轨迹线的宽度，不影响其他属性
            line.setAttribute('stroke-width', width);
            line.setAttribute('stroke-linecap', 'round');
            
            // 确保其他样式属性保持不变
            line.style.stroke = line.getAttribute('stroke');
            line.style.opacity = line.getAttribute('opacity');
            line.style.fill = 'none'; // 确保没有填充
        }});
        
        console.log('调整了 ' + trajectoryLines.length + ' 条轨迹线的宽度为: ' + width);
    }}

    // 直接获取地图容器并绑定事件
    function bindZoomEvents() {{
        var map = window.{map_name};
        var container = map.getContainer();
        
        // 监听鼠标滚轮
        container.addEventListener('wheel', function(e) {{
            console.log('鼠标滚轮事件');
            
            // 延迟一小段时间，让Leaflet先处理缩放
            setTimeout(function() {{
                var zoomLevel = map.getZoom();
                console.log('当前缩放级别:', zoomLevel);
                
                // 根据缩放等级调整线宽
                if (zoomLevel < {small_zoomlevel}) {{
                    // 小比例尺（全国视图） - 细线
                    adjustTrajectoryWidth(4);
                }} else if (zoomLevel == {small_zoomlevel}) {{
                    // 大比例尺（城市/幅宽视图） - 粗线
                    adjustTrajectoryWidth({small_line_width});
                }} else if (zoomLevel == {mid_zoomlevel}) {{
                    // 大比例尺（城市/幅宽视图） - 粗线
                    adjustTrajectoryWidth({mid_line_width});
                //}}  else if (zoomLevel == {big_zoomlevel}) {{
                    // 放大级别 - 细线
                //    adjustTrajectoryWidth({big_line_width});
                }} else {{
                    // 其他级别 - 细线
                    adjustTrajectoryWidth(4);
                }}  
            }}, 150);
        }}, {{ passive: true }});
    }}
    
    // 页面加载后执行
    window.addEventListener('load', function() {{
        setTimeout(bindZoomEvents, 1000);
    }});

    // 初始调整
    setTimeout(function() {{
        adjustTrajectoryWidth(4); // 初始宽度
    }}, 1000);
    </script>
    """

    # 添加控件到地图
    map_obj.get_root().html.add_child(folium.Element(zoom_control_html))
    
    return map_obj


# ---------------------- 4. 可视化优化（减少DOM元素） ----------------------
def visualize_clusters(tasks_info,subpoint,swath_width,search_range, output_file="map_with_clusters.html"):
    if not isinstance(tasks_info, pd.DataFrame):
        tasks_info = pd.DataFrame(tasks_info).T
    coords_np = np.array(tasks_info['LLA'].to_list())
    """优化可视化：减少不必要的标记，提升渲染速度"""
    if len(tasks_info)==0:
        print("无聚类结果可可视化")
        return
    
    # 计算全局中心点（用向量平均替代循环）
    avg_lat = np.mean(coords_np[:, 0])
    avg_lon = np.mean(coords_np[:, 1])
    
    # 初始化地图（减少初始加载的瓦片数量）
    my_map = folium.Map(
        location=(avg_lat, avg_lon),
        zoom_start=7,  # 降低初始缩放级别，减少瓦片加载
        control_scale=True,
        tiles=None
        # tiles="https://webst02.is.autonavi.com/appmaptile?style=6&x={x}&y={y}&z={z}",
    )

    # 添加街道图图层（默认为地形图，添加一个街道图选项）
    folium.TileLayer(
        tiles='https://webst02.is.autonavi.com/appmaptile?style=6&x={x}&y={y}&z={z}',
        attr='高德地图',
        name='高德地形图',
        overlay=False,
        control=True
    ).add_to(my_map)

    # 添加街道图图层（默认为地形图，添加一个街道图选项）
    folium.TileLayer(
        tiles='https://webst02.is.autonavi.com/appmaptile?style=8&x={x}&y={y}&z={z}',
        attr='高德地图',
        name='高德街道图',
        overlay=True,
        control=True
    ).add_to(my_map)

    # 添加额外控件
    plugins.Fullscreen().add_to(my_map)
    plugins.MeasureControl().add_to(my_map)
    plugins.MousePosition(position='bottomright',separator=' | ',prefix='经纬度:').add_to(my_map)
    plugins.Draw(export=True,position='topleft',draw_options={
            'polyline': {'metric': True},
            'polygon': {'showArea': True},
            'circle': {
                'metric': True,
                'shapeOptions': {
                    'radius': swath_width*500,  # 半径为4000米 = 直径8km
                    'fillColor': '#3388ff',
                    'color': '#3388ff',
                    'weight': 2,
                    'opacity': 1,
                    'fillOpacity': 0.2
                },
                 'showRadius': True,
            },
            'rectangle': {'showArea': True}
        },
        edit_options={
            'edit': True,
            'remove': True}
    ).add_to(my_map)

    # 添加自定义样式来调整比例尺位置
    scale_style_html = '''
    <style>
    /* 调整比例尺位置到右下角 */
    .leaflet-control-scale {
        position: fixed !important;
        bottom: 5px !important;
        right: 180px !important; /* 避开鼠标位置控件 */
        z-index: 998 !important;
    }
    
    /* 调整比例尺样式 */
    .leaflet-control-scale-line {
        background-color: rgba(255, 255, 255, 0.9) !important;
        border: 2px solid #333 !important;
        border-top: none !important;
        color: #333 !important;
        font-size: 12px !important;
        font-weight: bold !important;
        padding: 2px 5px !important;
    }
    </style>
    '''
    
    my_map.get_root().html.add_child(folium.Element(scale_style_html))

    if subpoint:
        draw_advanced_trajectories(subpoint,my_map,search_range)
    # 定义颜色（限制颜色数量，避免过多DOM操作）
    colors = ['#FF5252', '#448AFF', '#4CAF50', '#FFC107', '#9C27B0', '#FF9800', '#795548', '#607D8B']
    cluster_color = {i: colors[i % len(colors)] for i, c in enumerate(tasks_info)}
    
    # 批量添加点标记（用CircleMarker且减少弹窗复杂度）
    # for id, task_info in tasks_info.iterrows():
    for idnum,info in enumerate(tasks_info.iterrows()):
        id,task_info = info
        cid = id
        color = cluster_color[idnum % len(colors)]
        if ('sub_LLA' in task_info.index) and (not np.all(pd.isna(task_info['sub_LLA']))) :
            points = np.array(task_info["sub_LLA"])
            
            # 向量化处理点坐标
            lats, lons,locations = points[:, 0], points[:, 1],task_info['location']
            for lat, lon,location in zip(lats, lons,locations):
                folium.CircleMarker(
                    location=(lat, lon),
                    radius=4,  # 缩小点大小，减少渲染负担
                    color=color,
                    fill=True,
                    fill_opacity=0.6,
                    popup=f"聚类{cid},location:{location}"  # 简化弹窗内容
                ).add_to(my_map)
            points_num = len(points)
        else:
            points_num = 1
        
        # 添加范围圆和中心点（每个聚类只添加一次）
        center = task_info["LLA"]
        if task_info['location_type']=='point':
            radius = swath_width*500
        else:
            radius = task_info['location_diameter']/2*1000
        location_str = task_info['location']
        folium.Circle(
            location=center[:2],
            radius=radius,
            color=color,
            fill=True,
            fill_opacity=0.1,
            popup=f'''<div style="font-size: 14px; width: 200px;">聚类{cid}（{points_num}个点）<br>lat:{center[0]:.4f},lon:{center[1]:.4f}<br>location: <br> {location_str}</div>'''
        ).add_to(my_map)
        
        folium.Marker(
            location=center[:2],
            icon=folium.DivIcon(html=f"""
                <div style="background:{color};color:white;border-radius:50%;width:16px;height:16px;
                            text-align:center;line-height:16px;font-size:10px;">{cid}</div>
            """)
        ).add_to(my_map)
    
    # 简化图例（减少HTML元素）
    legend_html = '''
    <div style="position:fixed;bottom:20px;left:20px;z-index:9999;background:white;padding:8px;border-radius:4px;box-shadow:0 1px 3px #888;">
        <b style="font-size:12px;">聚类</b>
    '''
    for idnum,info in enumerate(tasks_info.iterrows()):
        id,task_info = info# 只显示前10个聚类的图例（避免过长）
        if task_info['location_type']=='point':
            legend_html += f'''
            <div style="font-size:10px;margin:2px 0;">
                <span style="display:inline-block;width:8px;height:8px;border-radius:50%;background:{cluster_color[idnum% len(colors)]};"></span>
                聚类{id}（{len(task_info['sub_LLA'])}）
            </div>
            '''
        else:
            legend_html += f'''
            <div style="font-size:10px;margin:2px 0;">
                <span style="display:inline-block;width:8px;height:8px;border-radius:50%;background:{cluster_color[idnum% len(colors)]};"></span>
                聚类{id}
            </div>
            '''
    if len(tasks_info) > 10:
        legend_html += f'<div style="font-size:10px;">... 共{len(tasks_info)}个聚类</div>'
    legend_html += '</div>'
    my_map.get_root().html.add_child(folium.Element(legend_html))

    # 保存并打开
    os.makedirs(os.path.dirname(output_file), exist_ok=True)
    my_map.save(output_file)
    webbrowser.open(f'file://{os.path.abspath(output_file)}')