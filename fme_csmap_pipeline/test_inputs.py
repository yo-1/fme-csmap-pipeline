import importlib.util
import json
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
import zipfile
from unittest.mock import patch
import numpy as np
import input_sources as inputs
import gsi_dem as gsi
import point_inputs as points
import forest_dem as forest


def config(**kwargs):
    return {**inputs.DEFAULTS,'cell_size':1.,'source_nodata':None,'target_crs':'EPSG:6677',
            'max_pixels':10000000,**kwargs}


def xml(values='地表面,10\n地表面,0\n海水面,0\n地表面,-9999\n地表面,-2',start='1 0',crs='fguuid:jgd2011.bl',order='+x-y'):
    return f'''<?xml version="1.0" encoding="UTF-8"?>
<Dataset xmlns="http://fgd.gsi.go.jp/spec/2008/FGD_GMLSchema" xmlns:gml="http://www.opengis.net/gml/3.2">
<DEM><mesh>533900</mesh><coverage>
<gml:boundedBy><gml:Envelope srsName="{crs}"><gml:lowerCorner>35 139</gml:lowerCorner><gml:upperCorner>35.002 139.003</gml:upperCorner></gml:Envelope></gml:boundedBy>
<gml:gridDomain><gml:Grid dimension="2"><gml:limits><gml:GridEnvelope><gml:low>0 0</gml:low><gml:high>2 1</gml:high></gml:GridEnvelope></gml:limits></gml:Grid></gml:gridDomain>
<gml:rangeSet><gml:DataBlock><gml:tupleList>{values}</gml:tupleList></gml:DataBlock></gml:rangeSet>
<gml:coverageFunction><gml:GridFunction><gml:sequenceRule order="{order}">Linear</gml:sequenceRule><gml:startPoint>{start}</gml:startPoint></gml:GridFunction></gml:coverageFunction>
</coverage></DEM></Dataset>'''.encode('utf-8')


class InputTests(unittest.TestCase):
    def test_unicode_lidar_path_is_staged_with_ascii_name(self):
        with tempfile.TemporaryDirectory(prefix='csmap_ascii_') as tmp:
            root=Path(tmp);source=root/'日本語点群.laz';source.write_bytes(b'test')
            staged,staged_path,method=points.stage_unicode_source(source,root/'work',0)
            self.assertTrue(staged.isascii())
            self.assertEqual(Path(staged).read_bytes(),b'test')
            self.assertIn(method,('hardlink','copy'))
            staged_path.unlink()

    def test_ascii_lidar_path_is_not_replaced(self):
        with tempfile.TemporaryDirectory(prefix='csmap_ascii_') as tmp:
            source=Path(tmp)/'cloud.laz';source.write_bytes(b'test')
            staged,staged_path,method=points.stage_unicode_source(source,Path(tmp)/'work',0)
            self.assertEqual(staged,str(source.resolve()))
            self.assertIsNone(staged_path);self.assertIsNone(method)

    def test_lem_metadata_and_fixed_width_values(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);header=root/'09aa00.csv';lem=root/'09aa00.lem'
            header.write_text('東西方向の点数,3\n南北方向の点数,2\n東西方向のデータ間隔,1\n南北方向のデータ間隔,1\n区画左下X座標,0\n区画左下Y座標,0\n区画右上X座標,200\n区画右上Y座標,300\n平面直角座標系番号,9\n',encoding='cp932')
            lines=[]
            for row,values in enumerate(([1000,-9999,1020],[1100,1110,-1111]),1):
                lines.append(' '*6+f'{row:4d}'+''.join(f'{v:5d}' for v in values))
            lem.write_text('\r\n'.join(lines)+'\r\n',encoding='ascii')
            a,gt,meta=forest.read_lem(lem,header,100)
            np.testing.assert_array_equal(a,[[100,inputs.NODATA,102],[110,111,inputs.NODATA]])
            self.assertEqual(gt,(0.,1.,0.,2.,0.,-1.));self.assertEqual(meta['zone'],9)

    def test_forest_classification_and_xyz_detection(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);grid=root/'grid.csv';grid.write_text('X,Y,Z\n10,20,30\n11,20,31\n')
            tif=root/'dem.tif';tif.touch();tfw=root/'dem.tfw';tfw.touch()
            records=forest.classify_sources([grid,tif,tfw])
            self.assertEqual([r['kind'] for r in records],['grid','raster'])
            detected=forest.autodetect_xyz(grid)
            self.assertEqual(detected['text_skip_rows'],1);self.assertEqual(detected['text_delimiter'],'comma')
            self.assertEqual(detected['text_axis_order'],'north_east')

    def test_world_file_pair_case_insensitive(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);tif=root/'DEM.TIF';tif.touch()
            self.assertFalse(inputs.has_world_file(tif))
            (root/'dem.TFW').touch()
            self.assertTrue(inputs.has_world_file(tif))

    def test_forest_grid_cell_inference(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/'grid.csv'
            p.write_text('X,Y,Z\n100,200,1\n100.5,200,2\n100,199.5,3\n100.5,199.5,4\n')
            detected=forest.autodetect_xyz(p)
            self.assertEqual(inputs.infer_grid_cell(p,{**config(),**detected}),.5)

    def test_forest_zip_extracts_pairs_and_rejects_traversal(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);archive=root/'forest.zip'
            header='東西方向の点数,1\n南北方向の点数,1\n東西方向のデータ間隔,1\n南北方向のデータ間隔,1\n区画左下X座標,0\n区画左下Y座標,0\n区画右上X座標,100\n区画右上Y座標,100\n'
            with zipfile.ZipFile(archive,'w') as z:
                z.writestr('tile/a.csv',header.encode('cp932'));z.writestr('tile/a.lem',' '*6+'   1'+' 1000\r\n')
                z.writestr('readme.pdf',b'ignored')
            paths,archives=forest.expand_sources([archive],root/'work')
            self.assertEqual(len(forest.classify_sources(paths)),1);self.assertEqual(archives[0]['members'],2)
            bad=root/'bad.zip'
            with zipfile.ZipFile(bad,'w') as z:z.writestr('../evil.csv','1,2,3')
            with self.assertRaises(ValueError):forest.extract_archive(bad,root/'badwork')

    def test_gsi_start_order_and_nodata(self):
        a,gt,crs,meta=next(gsi.parse_dem(xml()))
        np.testing.assert_array_equal(a,[[inputs.NODATA,10,0],[inputs.NODATA,inputs.NODATA,-2]])
        np.testing.assert_allclose(gt,[139,.001,0,35.002,0,-.001])
        self.assertEqual(crs,'EPSG:6668');self.assertEqual(meta['start_point'],[1,0])

    def test_gsi_short_tail_and_multiple_dem(self):
        a,*_=next(gsi.parse_dem(xml('地表面,5','2 1')))
        self.assertEqual(a[-1,-1],5)
        self.assertEqual(np.count_nonzero(a!=inputs.NODATA),1)
        self.assertEqual(list(gsi.parse_dem(b'<metadata/>')),[])

    def test_gsi_accepts_northward_linear_traversal(self):
        # +yは北向き：最下行（行番号1）から上へ走査する
        a,_,_,meta=next(gsi.parse_dem(xml('地表面,1\n地表面,2\n地表面,3\n地表面,4\n地表面,5\n地表面,6',
            start='0 1',order='+x+y')))
        np.testing.assert_array_equal(a,[[4,5,6],[1,2,3]])
        self.assertEqual(meta['traversal_order'],'+x+y')

    def test_gsi_real_layout_full_grid_from_north_west(self):
        # 国土地理院の実データと同じ形（+x-y、startPoint 0 0、格子の全セル分のタプル）。
        # v0.8.0までは最終行から走査したため"Too many GSI tuples"で失敗していた。
        a,gt,_,meta=next(gsi.parse_dem(xml('地表面,1\n地表面,2\n地表面,3\n地表面,4\n地表面,5\n地表面,6',
            start='0 0',order='+x-y')))
        np.testing.assert_array_equal(a,[[1,2,3],[4,5,6]])
        self.assertEqual(meta['populated_count'],6)
        np.testing.assert_allclose(gt,[139,.001,0,35.002,0,-.001])

    def test_gsi_too_many_tuples_still_rejected(self):
        with self.assertRaises(ValueError):
            list(gsi.parse_dem(xml('\n'.join(['地表面,1']*7),start='0 0',order='+x-y')))

    def test_gsi_unknown_crs_not_guessed(self):
        _,_,srs,_=next(gsi.parse_dem(xml(crs='EPSG:4326')))
        self.assertEqual(srs,'EPSG:4326')
        with self.assertRaises(ValueError):list(gsi.parse_dem(xml(crs='')))

    def test_gsi_jgd2024_alias_and_shiftjis(self):
        _,_,srs,meta=next(gsi.parse_dem(xml(crs='fguuid:jgd2024.bl')))
        self.assertEqual(srs,'EPSG:6668');self.assertTrue(meta['jgd2024_horizontal_alias'])
        sjis=xml().decode('utf-8').replace('encoding="UTF-8"','encoding="Shift_JIS"').encode('shift_jis')
        np.testing.assert_array_equal(next(gsi.parse_dem(sjis))[0],next(gsi.parse_dem(xml()))[0])

    def test_gsi_reject_overflow_bad_grid_and_entities(self):
        for data in (xml(start='3 0'),xml('地表面,1\n'*7),xml().replace(b'Linear',b'Boustrophedonic'),
                     b'<!DOCTYPE Dataset [<!ENTITY foo "bar">]><Dataset/>'):
            with self.assertRaises(ValueError):list(gsi.parse_dem(data))
        with self.assertRaises(ValueError):list(gsi.parse_dem(xml(),max_pixels=5))

    def test_discovery_case_recursion_and_duplicates(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);sub=root/'sub';sub.mkdir()
            a=root/'a.LAZ';b=sub/'DEM[1].las';a.touch();b.touch();(root/'notes.txt').touch()
            self.assertEqual(inputs.discover([str(root),str(a)],root,config(input_type='lidar')),[str(a),str(b)])
            self.assertEqual(inputs.discover([str(root)],root,config(input_type='lidar',recursive=False)),[str(a)])
            with self.assertRaises(ValueError):inputs.discover([str(a)],root,config(input_type='gsi'))

    def test_text_columns_axes_nodata_encoding(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/'測量.csv';p.write_text('番号,X,Y,Z\n1,100,200,0\n2,101,200,-9999\n3,102,200,-3\n',encoding='cp932')
            c=config(text_columns=[2,3,4],text_axis_order='north_east',text_encoding='cp932',source_nodata=-9999)
            self.assertEqual(list(inputs.text_rows(p,c)),[(200.,100.,0.),(200.,102.,-3.)])
            p.write_text('100  200  3\n',encoding='utf-8')
            self.assertEqual(list(inputs.text_rows(p,config(text_skip_rows=0,text_delimiter='space'))),[(100.,200.,3.)])

    def test_text_bad_rows_are_errors(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/'x.csv';p.write_text('X,Y,Z\n1,nan,3\n')
            with self.assertRaises(ValueError):list(inputs.text_rows(p,config()))
            p.write_text('X,Y,Z\n1,2\n')
            with self.assertRaises(ValueError):list(inputs.text_rows(p,config()))

    def test_regular_grid_pixel_centers_and_holes(self):
        class SRS:
            def IsProjected(self):return True
            def GetLinearUnits(self):return 1
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/'grid.csv';p.write_text('X,Y,Z\n10,20,100\n11,20,101\n10,21,110\n')
            with patch.object(inputs,'crs_of',return_value=SRS()),patch.object(inputs,'raster_write') as write:
                inputs.text_grid(p,Path(tmp)/'grid.tif',config(input_crs='EPSG:6677'),None,None)
                a=write.call_args.args[1];gt=write.call_args.args[2]
                np.testing.assert_array_equal(a,[[110,inputs.NODATA],[100,101]])
                self.assertEqual(gt,(9.5,1.,0,21.5,0,-1.))
                p.write_text('X,Y,Z\n10,20,100\n10.3,20,101\n')
                with self.assertRaises(ValueError):inputs.text_grid(p,Path(tmp)/'bad.tif',config(input_crs='EPSG:6677'),None,None)

    def test_settings_validation(self):
        inputs.validate_input(config())
        for extra in [dict(text_columns=[1,1,3]),dict(ground_classes=[-1]),dict(point_radius=0),
            dict(input_type='text'),dict(lidar_mode='guess'),dict(point_tile_size=9999),
            dict(forest_axis_order='guess'),dict(forest_lem_coordinate_scale='bad'),dict(forest_grid_cell='bad')]:
            with self.assertRaises(ValueError):inputs.validate_input(config(**extra))


    def test_point_radius_modes_and_writer_halo(self):
        import math
        for input_type, text_mode, reader in (
            ("lidar", "grid", "readers.las"),
            ("text", "points", "readers.text"),
        ):
            for cell in (0.5, 1.0, 2.0, 5.0, 10.0):
                c = config(input_type=input_type, text_mode=text_mode,
                           cell_size=cell, point_radius_mode="auto", point_radius=7.0)
                record = inputs.point_radius_record(c)
                self.assertTrue(record["applied"])
                self.assertAlmostEqual(record["effective_radius_m"], cell * math.sqrt(2))
                self.assertEqual(c["point_radius"], 7.0)
                records = [dict(read_path="test.laz", reader=reader, crs="EPSG:6677")]
                pipeline, halo = points.build_pipeline(records, (0, 0, 64*cell, 64*cell), c, "out.tif")
                writer = pipeline["pipeline"][-1]
                self.assertAlmostEqual(writer["radius"], record["effective_radius_m"])
                self.assertEqual(writer["window_size"], 0)
                self.assertEqual(halo, points.point_halo(c))
                self.assertEqual(halo, 4)
                self.assertAlmostEqual(writer["origin_x"], -halo * cell)
                c["point_radius_mode"] = "manual"
                self.assertEqual(inputs.point_radius_record(c)["effective_radius_m"], 7.0)
                del c["point_radius_mode"]
                self.assertEqual(inputs.point_radius_record(c)["effective_radius_m"], 7.0)
                del c["point_radius"]
                self.assertEqual(inputs.point_radius_record(c)["effective_radius_m"], 2.0)

    def test_point_radius_invalid_and_not_applicable(self):
        for radius in (0, -1, float("nan"), float("inf"), True):
            with self.assertRaises(ValueError):
                inputs.validate_input(config(point_radius=radius))
        with self.assertRaises(ValueError):
            inputs.validate_input(config(point_radius_mode="unknown"))
        for input_type in ("raster", "gsi", "forest", "text"):
            c = config(input_type=input_type, text_mode="grid", point_radius_mode="auto")
            self.assertFalse(inputs.point_radius_record(c)["applied"])
            self.assertIsNone(inputs.point_radius_record(c)["effective_radius_m"])

    def test_point_radius_config_and_cli(self):
        import csmap_pipeline as pipeline
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / "data.las"
            src.touch()
            path = root / "config.json"
            base = dict(inputs=[str(src)], input_type="lidar", output_dir=str(root/"out"),
                        target_crs="EPSG:6677", cell_size=2.0, confirm_elevation_metres=True)
            for extra, expected in (({}, 2.0), (dict(point_radius=3.0), 3.0),
                                    (dict(point_radius_mode="auto", point_radius=7.0), 2.0*2**0.5)):
                path.write_text(json.dumps({**base, **extra}))
                c = pipeline.read_config(path)
                self.assertAlmostEqual(inputs.point_radius_record(c)["effective_radius_m"], expected)
            with patch.object(sys, "argv", ["csmap_pipeline.py", "--config", str(path), "--point-radius", "4"]), patch.object(pipeline, "run") as run:
                pipeline.main()
                self.assertEqual(inputs.point_radius_record(run.call_args.args[0])["effective_radius_m"], 4.0)

    def test_pdal_branch_tags_and_halo(self):
        records=[dict(read_path=f'file{i}.laz',reader='readers.las',crs='EPSG:6677') for i in range(2)]
        c=config(input_type='lidar',ground_classes=[2,8],lidar_mode='classified')
        pipe,halo=points.build_pipeline(records,(0,0,512,512),c,'out.tif')
        stages=pipe['pipeline'];writer=stages[-1]
        self.assertEqual(writer['inputs'],['K0','K1']);self.assertEqual(writer['window_size'],0)
        self.assertEqual(writer['origin_x'],-halo)
        self.assertEqual(writer['width'],512+2*halo)
        self.assertIn('Classification == 8',stages[3]['expression'])
        self.assertEqual(stages[4]['type'],'readers.las')
        self.assertEqual(stages[5]['inputs'],['R1'])

    def test_auto_classification_resets_and_preserves_review_output(self):
        records=[dict(read_path='a.laz',reader='readers.las',crs='EPSG:6677')]
        pipe,halo=points.build_pipeline(records,(0,0,512,512),config(input_type='lidar',lidar_mode='auto'),'out.tif','review.laz')
        stages=pipe['pipeline']
        self.assertGreater(halo,36)
        self.assertTrue(any(s.get('value')=='Classification = 0' for s in stages))
        self.assertTrue(any(s.get('filename')=='review.laz' for s in stages))
        self.assertEqual(stages[-1]['inputs'],['GROUND'])

    def test_process_and_pre_cancel(self):
        with tempfile.TemporaryDirectory() as tmp:
            log=Path(tmp)/'log.json'
            result=points.run_process(sys.executable,['-c','import json; print(json.dumps({"ok":True}))'],log,json_output=True)
            self.assertEqual(result,{'ok':True})
            class Feedback:
                def isCanceled(self):return True
            with self.assertRaises(RuntimeError):points.run_process(sys.executable,['-c','pass'],log,Feedback())


    def test_forest_nodata_codes_excludes_band_nodata(self):
        self.assertEqual(inputs.forest_nodata_codes(-9999.,-9999.),(-1111.,))
        self.assertEqual(inputs.forest_nodata_codes(-32768.,-9999.),(-9999.,-1111.))
        self.assertEqual(inputs.forest_nodata_codes(None,None),(-9999.,-1111.))
        self.assertEqual(inputs.forest_nodata_codes(None,-5.),(-9999.,-1111.,-5.))

    def test_mask_forest_nodata_codes_skips_open_when_no_codes(self):
        class NoGDAL:
            def Open(self,path):raise AssertionError('must not open')
        self.assertEqual(inputs.mask_forest_nodata_codes('a.tif','b.tif',(),None,NoGDAL()),('a.tif',None,0))


@unittest.skipUnless(importlib.util.find_spec('osgeo'),'GDAL unavailable')
class GDALInputTests(unittest.TestCase):
    def test_zipped_xml_to_aligned_dem(self):
        import zipfile
        from osgeo import gdal,osr
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);archive=root/'dem.zip'
            with zipfile.ZipFile(archive,'w') as z:
                z.writestr('../../not-extracted.xml',xml('地表面,100\n'*6,start='0 0'))
                z.writestr('metadata.xml','<metadata/>')
            c=config(input_type='gsi',inputs=[str(archive)],cell_size=10.)
            result,report=inputs.prepare_inputs(c,root/'input',gdal,osr)
            self.assertEqual(report['status'],'completed')
            self.assertEqual(len(result['inputs']),1)
            ds=gdal.Open(result['inputs'][0]);self.assertIsNotNone(ds)
            self.assertEqual(ds.GetRasterBand(1).GetNoDataValue(),inputs.NODATA)
            a=ds.ReadAsArray();np.testing.assert_allclose(a[a!=inputs.NODATA],100.,atol=.001)
            ds=None
            self.assertFalse((root/'not-extracted.xml').exists())


    def _forest_tiff(self, gdal, osr, path, array, nodata):
        ds=gdal.GetDriverByName('GTiff').Create(str(path),array.shape[1],array.shape[0],1,gdal.GDT_Float32)
        ds.SetGeoTransform((0.,1.,0.,10.,0.,-1.))
        srs=osr.SpatialReference();srs.ImportFromEPSG(6677);ds.SetProjection(srs.ExportToWkt())
        if nodata is not None:ds.GetRasterBand(1).SetNoDataValue(nodata)
        ds.GetRasterBand(1).WriteArray(array);ds=None

    def _prepare_forest(self, gdal, osr, root, array, nodata, **kwargs):
        tif=root/'dem.tif';self._forest_tiff(gdal,osr,tif,array,nodata)
        c=config(input_type='forest',inputs=[str(tif)],**kwargs)
        result,report=inputs.prepare_inputs(c,root/'work',gdal,osr)
        ds=gdal.Open(result['inputs'][0]);a=ds.ReadAsArray();ds=None
        return a,report

    def test_forest_tiff_masks_codes_that_differ_from_nodata_tag(self):
        from osgeo import gdal,osr
        array=np.full((10,10),100.,dtype='float32')
        array[2,2]=-9999.;array[5,5]=-1111.;array[8,8]=-32768.
        with tempfile.TemporaryDirectory() as tmp:
            a,report=self._prepare_forest(gdal,osr,Path(tmp),array,-32768.)
            self.assertEqual(report['detected'][0]['extra_nodata_cells'],2)
            valid=a[a!=inputs.NODATA]
            self.assertTrue(valid.size>0)
            np.testing.assert_allclose(valid,100.,atol=.001)

    def test_forest_tiff_without_nodata_tag_masks_both_codes(self):
        from osgeo import gdal,osr
        array=np.full((10,10),100.,dtype='float32');array[2,2]=-9999.;array[5,5]=-1111.
        with tempfile.TemporaryDirectory() as tmp:
            a,report=self._prepare_forest(gdal,osr,Path(tmp),array,None)
            self.assertEqual(report['detected'][0]['extra_nodata_cells'],2)
            np.testing.assert_allclose(a[a!=inputs.NODATA],100.,atol=.001)

    def test_forest_tiff_without_extra_codes_is_not_copied(self):
        from osgeo import gdal,osr
        array=np.full((10,10),100.,dtype='float32');array[2,2]=-9999.
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            a,report=self._prepare_forest(gdal,osr,root,array,-9999.)
            self.assertEqual(report['detected'][0]['extra_nodata_cells'],0)
            self.assertEqual(list((root/'work').glob('forest_masked_*')),[])
            np.testing.assert_allclose(a[a!=inputs.NODATA],100.,atol=.001)


@unittest.skipUnless(importlib.util.find_spec('osgeo') and shutil.which('pdal'),'GDAL/PDAL unavailable')
class PDALInputTests(unittest.TestCase):

    def test_sparse_point_radius_boundary_and_nodata(self):
        from osgeo import gdal, osr

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            text = root / "sparse.csv"
            text.write_text("X,Y,Z\n63.5,10.5,100\n65.5,10.5,200\n65.5,20.5,200\n")
            las = root / "sparse.las"
            spec = root / "create.json"
            spec.write_text(json.dumps({"pipeline": [
                {"type": "readers.text", "filename": str(text),
                 "override_srs": "EPSG:6677"},
                {"type": "writers.las", "filename": str(las),
                 "minor_version": 4, "dataformat_id": 6},
            ]}))
            points.run_process(shutil.which("pdal"), ["pipeline", str(spec)], root / "create.log")

            def sample(paths, x, y):
                for path in paths:
                    ds = gdal.Open(path)
                    gt = ds.GetGeoTransform()
                    col = int(np.floor((x - gt[0]) / gt[1]))
                    row = int(np.floor((y - gt[3]) / gt[5]))
                    if 0 <= col < ds.RasterXSize and 0 <= row < ds.RasterYSize:
                        return float(ds.ReadAsArray(col, row, 1, 1)[0, 0])
                self.fail("Sample cell missing from output blocks")

            for src, kind in ((text, "text"), (las, "lidar")):
                for mode in ("auto", "manual"):
                    c = config(input_type=kind, text_mode="points",
                               input_crs="EPSG:6677", lidar_mode="ground_only",
                               inputs=[str(src)], point_tile_size=64,
                               point_radius_mode=mode, point_radius=0.5)
                    prepared, report = inputs.prepare_inputs(
                        c, root / (kind + "_" + mode), gdal, osr)
                    self.assertEqual(report["point_radius"], inputs.point_radius_record(c))
                    # The first of these two source points is in an adjacent block.
                    self.assertAlmostEqual(sample(prepared["inputs"], 64.5, 10.5),
                                           150.0 if mode == "auto" else inputs.NODATA, places=3)
                    self.assertEqual(sample(prepared["inputs"], 70.5, 10.5), inputs.NODATA)


    def test_classified_las_and_laz_match_and_ignore_canopy(self):
        from osgeo import gdal,osr
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);text=root/'cloud.csv'
            with text.open('w') as f:
                f.write('X,Y,Z,Classification\n')
                for x in range(30,98):
                    for y in range(30,98):
                        f.write(f'{x+.5},{y+.5},100,2\n{x+.5},{y+.5},150,5\n')
            arrays=[]
            for ext in ('las','laz'):
                src=root/f'cloud.{ext}'
                pipeline={'pipeline':[{'type':'readers.text','filename':str(text),'override_srs':'EPSG:6677'},
                    {'type':'writers.las','filename':str(src),'minor_version':4,'dataformat_id':6}]}
                spec=root/f'create_{ext}.json';spec.write_text(json.dumps(pipeline))
                points.run_process(shutil.which('pdal'),['pipeline',str(spec)],root/f'create_{ext}.log')
                c=config(input_type='lidar',inputs=[str(src)],point_tile_size=64,point_radius=1.)
                prepared,report=inputs.prepare_inputs(c,root/f'work_{ext}',gdal,osr)
                for path in prepared['inputs']:
                    ds=gdal.Open(path);a=ds.ReadAsArray();ds=None
                    np.testing.assert_allclose(a[a!=inputs.NODATA],100,atol=.001)
                arrays.append([gdal.Open(p).ReadAsArray() for p in prepared['inputs']])
            self.assertEqual(len(arrays[0]),len(arrays[1]))
            for a,b in zip(*arrays):np.testing.assert_array_equal(a,b)

if __name__=='__main__':unittest.main(verbosity=2)
